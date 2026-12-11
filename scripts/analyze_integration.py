#!/usr/bin/env python3
"""Inspect a saved pipeline trial without launching workloads or changing inputs.

`passed` covers checks supported by the captured data. The stronger
`full_integration_verified` additionally requires runtime worker policy and,
for bpos, complete kernel-consumption diagnostics. Sampled dwell and service
associations do not imply proportional reservations in a blocking pipeline.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

from analyze_pipeline import analyze

TTL_NS = 250_000_000
CONTROL_INTERVAL_MS = 20
NICE_EXIT_GRACE_NS = 2_000_000_000  # Two maximum observer periods, as in the controller.
# Kernel sched_prio_to_weight, ordered from nice -20 to +19.
NICE_WEIGHTS = (
    88761, 71755, 56483, 46273, 36291, 29154, 23254, 18705, 14949, 11916,
    9548, 7620, 6100, 4904, 3906, 3121, 2501, 1991, 1586, 1277,
    1024, 820, 655, 526, 423, 335, 272, 215, 172, 137,
    110, 87, 70, 56, 45, 36, 29, 23, 18, 15,
)
STAGES = ('a', 'b', 'c')
ACTIVE_OBSERVATION_HEALTH = {'healthy','generation_reset','counter_reset','cold_start'}
FALLBACK_HEALTH = {'mapping_missing','mapping_invalid','mapping_error','mapping_changed',
                   'snapshot_busy','snapshot_error','uninitialized','observation_missing',
                   'observation_future','observation_expired','observation_unhealthy',
                   'source_missing','source_reused','source_stopped','worker_unregistered',
                   'worker_wrong_process','worker_missing','worker_reused','worker_stopped',
                   'generation_reset','counter_reset','cold_start','terminal'}


def read_rows(path):
    with Path(path).open(newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        rows = list(reader)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError(f'missing or duplicate CSV header: {path}')
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f'malformed or truncated CSV row: {path}')
    return rows


def integer(row, key):
    return int(row[key])


def mismatched_snapshot_inputs(control, stage, source):
    """Compare the policy inputs recorded by both sides of the telemetry mapping."""
    label = STAGES[stage]
    mismatches = []
    for field in ('queued', 'held'):
        name = f'{field}_{label}'
        try:
            matches = integer(control, name) == integer(source, field)
        except (KeyError, ValueError):
            matches = False
        if not matches:
            mismatches.append(name)
    sampled, now = integer(source, 'last_sample_ns'), integer(control, 'time_ns')
    name = f'sample_age_{label}_ms'
    try:
        recorded = Decimal(control.get(name, ''))
        if sampled == 0 or sampled > now:
            matches = recorded.is_nan()
        else:
            matches = recorded.is_finite() and abs(recorded * 1_000_000 - (now - sampled)) <= 2
    except InvalidOperation:
        matches = False
    if not matches:
        mismatches.append(name)
    return mismatches


def stage_event_matches(event, stage, leader, finished):
    """A FIFO stage first sees a cohort while its leading request is alive."""
    if leader is None or integer(event, 'stage') != stage or integer(event, 'id') != integer(leader, 'id'):
        return False
    end = finished.get(integer(leader, 'id'))
    return end is not None and integer(leader, 'intended_ns') <= integer(event, 'observed_ns') <= end


def controller_tick_ns(row):
    if 'tick_start_ns' in row:
        return integer(row, 'tick_start_ns')
    # Some earlier builds overwrote the tick timestamp when rechecking freshness.
    time = integer(row, 'time_ns')
    return None if time == int(row.get('update_begin_ns', -1)) else time


def controller_tick_gaps(rows):
    ticks = [controller_tick_ns(row) for row in rows]
    if None in ticks:
        return []
    return [b-a for a,b in zip(ticks,ticks[1:])]


def publication_bounds(row):
    """Return the narrowest recorded interval enclosing a successful map write."""
    begin, end = integer(row,'update_begin_ns'), integer(row,'update_end_ns')
    if not any(key in row for key in ('tick_start_ns','map_publish_begin_ns','map_publish_end_ns')):
        return begin, end, 'backend'
    try:
        start = integer(row,'map_publish_begin_ns')
        stop = integer(row,'map_publish_end_ns')
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('missing map publication timestamps') from error
    if not begin <= start <= stop <= end or not math.isclose(
            (stop-start)/1000, float(row['map_update_us']), rel_tol=0, abs_tol=0.000001):
        raise ValueError('map publication interval disagrees with backend timing')
    return start, stop, 'map_publish'


def weights(row, prefix='weight_'):
    return tuple(integer(row, prefix+s) for s in STAGES)


def summary(values):
    finite = sorted(float(value) for value in values if value is not None and math.isfinite(float(value)))
    if not finite:
        return {'count':0, 'min':None, 'p50':None, 'p95':None, 'p99':None, 'max':None, 'mean':None}
    def percentile(fraction):
        position=(len(finite)-1)*fraction
        low=int(position);high=min(low+1,len(finite)-1)
        return finite[low]+(finite[high]-finite[low])*(position-low)
    return {'count':len(finite),'min':finite[0],'p50':percentile(.5),
            'p95':percentile(.95),'p99':percentile(.99),'max':finite[-1],'mean':sum(finite)/len(finite)}


def observer_accounting(log):
    matches=re.findall(r'observer_cpu_ns=(\d+)\s+observer_wall_ns=(\d+)\s+observer_samples=(\d+)',log)
    if not matches:
        if 'observer_cpu_ns=' in log:
            raise ValueError('malformed observer CPU accounting record')
        return None
    if len(matches)!=1:
        raise ValueError('duplicate observer CPU accounting records')
    cpu,wall,samples=map(int,matches[0])
    if not 0<cpu<=wall or samples<=0:
        raise ValueError('invalid observer CPU accounting: require 0 < CPU <= wall and positive samples')
    return {'cpu_ns':cpu,'wall_ns':wall,'samples':samples,'cpu_ms':cpu/1e6,
            'cpu_percent_of_observed_span':100*cpu/wall,
            'interpretation':'Terminal observer thread CPU through log sync_data; includes sampling, publication, serialization and wakeups, excludes initial affinity setup and final accounting print. Percentage denominator is this observer wall-clock interval, including startup and drain.'}


@lru_cache(maxsize=2700)
def nice_for_weight(weight):
    target = math.log(weight * 1024.0 / 1000.0)
    index = min(range(len(NICE_WEIGHTS)), key=lambda i: abs(math.log(NICE_WEIGHTS[i]) - target))
    return index - 20


def check_controls(rows, mode, static_weights=(1000,1000,1000), ttl_ns=TTL_NS):
    issues = []
    expected_backend = 'dry' if mode=='linux' else 'nice' if mode=='nice' else 'bpos'
    epochs = set()
    previous = None
    for row in rows:
        epoch = integer(row,'epoch')
        output = weights(row)
        health = row['health']
        timing_fields = {'tick_start_ns','map_publish_begin_ns','map_publish_end_ns'}
        if timing_fields.intersection(row) and not timing_fields.issubset(row):
            issues.append({'code':'incomplete_controller_timing_schema','epoch':epoch})
        if epoch in epochs:
            issues.append({'code':'duplicate_controller_epoch','epoch':epoch})
        epochs.add(epoch)
        if previous is not None and (epoch != integer(previous,'epoch')+1 or
                                     integer(row,'time_ns') <= integer(previous,'time_ns') or
                                     integer(row,'controller_cpu_ns') < integer(previous,'controller_cpu_ns')):
            issues.append({'code':'controller_sequence_regressed','epoch':epoch})
        tick = controller_tick_ns(row)
        if 'tick_start_ns' in row and (not 0 < tick <= min(integer(row,'time_ns'), integer(row,'update_begin_ns')) or
                                       previous is not None and tick < integer(previous,'update_end_ns')):
            issues.append({'code':'invalid_controller_tick_start','epoch':epoch})
        previous = row
        if row['backend'] != expected_backend or integer(row,'backend_ok') != 1:
            issues.append({'code':'backend_failure_or_mismatch','epoch':epoch})
        observed, now = integer(row, 'observed_mono_ns'), integer(row, 'time_ns')
        begin, end = integer(row, 'update_begin_ns'), integer(row, 'update_end_ns')
        actuation = begin  # Legacy traces only bound the write by the backend interval.
        duration_us = (end - begin) / 1000
        backend_us = float(row['backend_update_us'])
        if not (math.isfinite(backend_us) and backend_us >= 0
                and abs(backend_us - duration_us) <= 0.000001):
            issues.append({'code':'backend_duration_mismatch','epoch':epoch})
        map_us = float(row['map_update_us'])
        if not 0 <= map_us <= duration_us or (expected_backend != 'bpos' and map_us != 0):
            issues.append({'code':'invalid_map_update_duration','epoch':epoch})
        if expected_backend == 'bpos' and integer(row,'backend_ok') == 1:
            try:
                actuation, _, _ = publication_bounds(row)
            except ValueError as error:
                issues.append({'code':'invalid_map_publication_interval','epoch':epoch,'detail':str(error)})
        elif row.get('map_publish_begin_ns') or row.get('map_publish_end_ns'):
            issues.append({'code':'unexpected_map_publication_interval','epoch':epoch})
        # A BPF decision can read its age clock again at the start of the
        # map write. Earlier controllers logged at or before backend entry.
        if begin > end or (now > begin and now != actuation):
            issues.append({'code':'controller_time_order','epoch':epoch})
        age=float(row['observation_age_ms'])
        if 0<observed<=now:
            if not math.isfinite(age) or abs(age-(now-observed)/1e6)>0.000001:
                issues.append({'code':'observation_age_mismatch','epoch':epoch})
        elif math.isfinite(age):
            issues.append({'code':'observation_age_mismatch','epoch':epoch})
        valid_output = all(150 <= w <= 2700 for w in output) and sum(output) == 3000
        if not valid_output:
            issues.append({'code':'invalid_output_vector','epoch':epoch})
        if health=='healthy':
            if mode=='static' and output != tuple(static_weights):
                issues.append({'code':'static_weights_changed','epoch':epoch})
        elif health in FALLBACK_HEALTH:
            if output != (1000,1000,1000):
                issues.append({'code':'fallback_not_equal','epoch':epoch})
        else:
            issues.append({'code':'unknown_health_reason','epoch':epoch,'reason':health})
        if health in ACTIVE_OBSERVATION_HEALTH or health=='terminal':
            # The snapshot was already read before backend entry, even when
            # the logged age clock comes from the later BPF map submission.
            if (integer(row,'run_id') <= 0 or integer(row,'source_pid') <= 0
                    or not 0 < observed <= min(now,begin)):
                issues.append({'code':'invalid_trusted_observation','epoch':epoch,'health':health})
            elif actuation-observed > ttl_ns:
                issues.append({'code':'observation_expired_at_actuation','epoch':epoch,
                               'age_ns':actuation-observed,'ttl_ns':ttl_ns})
        if ((health=='observation_future' and observed<=now) or
                (health=='observation_missing' and observed!=0) or
                (health=='observation_expired' and not (0<observed<now and now-observed>ttl_ns))):
            issues.append({'code':'incorrect_observation_fallback','epoch':epoch,'reason':health})
        if mode=='equal' and output != (1000,1000,1000):
            issues.append({'code':'equal_mode_changed','epoch':epoch})
        if expected_backend=='bpos':
            if any(row.get('published_'+stage,'') != str(output[i]) for i,stage in enumerate(STAGES)):
                issues.append({'code':'publication_readback_mismatch','epoch':epoch})
        if expected_backend=='nice' and valid_output:
            for stage, weight in zip(STAGES, output):
                requested, actual = row.get('requested_nice_'+stage,''), row.get('actual_nice_'+stage,'')
                expected = nice_for_weight(weight)
                if requested != str(expected):
                    issues.append({'code':'nice_request_weight_mismatch','epoch':epoch,'stage':stage,
                                   'expected':expected,'requested':requested})
                if actual and actual != requested:
                    issues.append({'code':'nice_readback_mismatch','epoch':epoch,'stage':stage})
    if not rows:
        issues.append({'code':'missing_controller_rows'})
    return issues


def expected_reason(event):
    stage = integer(event,'stage')
    if integer(event,'reason')==1 and stage==3:
        return 1
    if stage>=3:
        return 2
    if not integer(event,'present'):
        return 3
    updated, read = integer(event,'updated_mono_ns'), integer(event,'read_ns')
    if updated==0:
        return 4
    if read<updated:
        return 5
    if read-updated>TTL_NS:
        return 6
    vector=weights(event,'w_')
    if any(w<150 or w>2700 for w in vector) or sum(vector)!=3000:
        return 7
    return 0


def check_kernel(events, publications, tid_to_stage, worker_cpu):
    issues = []
    published = {integer(p,'epoch'):p for p in publications if p['backend']=='bpos' and integer(p,'backend_ok')==1}
    ordered = sorted(published.values(),key=lambda p:integer(p,'update_begin_ns'))
    try:
        bounds = {integer(p,'epoch'):publication_bounds(p) for p in ordered}
    except ValueError as error:
        return [{'code':'invalid_map_publication_interval','detail':str(error)}]
    next_end = {integer(p,'epoch'):bounds[integer(n,'epoch')][1] for p,n in zip(ordered,ordered[1:])}
    first_end = bounds[integer(ordered[0],'epoch')][1] if ordered else 2**64
    last = ordered[-1] if ordered else None
    for event in events:
        epoch = integer(event,'epoch')
        present = integer(event,'present')
        vector = weights(event,'w_')
        read_begin, read = integer(event,'read_begin_ns'), integer(event,'read_ns')
        start, stop = integer(event,'start_ns'), integer(event,'stop_ns')
        if not read_begin<=read<=start<=stop:
            issues.append({'code':'kernel_time_order','epoch':epoch})
        tid, stage = integer(event,'tid'),integer(event,'stage')
        if tid_to_stage.get(tid)!=stage:
            issues.append({'code':'kernel_worker_attribution','tid':tid,'stage':stage})
        if integer(event,'cpu')!=worker_cpu:
            issues.append({'code':'kernel_wrong_cpu','tid':tid})
        if present:
            publication=published.get(epoch)
            if publication is None:
                issues.append({'code':'unknown_kernel_epoch','epoch':epoch})
            else:
                expected=(weights(publication),integer(publication,'update_begin_ns'))
                if (vector,integer(event,'updated_mono_ns')) != expected:
                    issues.append({'code':'mixed_kernel_tuple','epoch':epoch})
                if read<bounds[epoch][0] or read_begin>next_end.get(epoch,2**64):
                    issues.append({'code':'publication_read_order','epoch':epoch})
        else:
            initial=(epoch==1 and read_begin<=first_end)
            withdrawal=(last is not None and epoch==integer(last,'epoch')+1 and read>=integer(last,'update_end_ns'))
            if vector!=(1000,1000,1000) or integer(event,'updated_mono_ns')!=0 or not(initial or withdrawal):
                issues.append({'code':'unknown_absent_publication','epoch':epoch})
        reason=expected_reason(event)
        effective=vector[stage] if reason==0 else 1000
        if integer(event,'reason')!=reason or integer(event,'effective_weight')!=effective:
            issues.append({'code':'kernel_effective_weight','epoch':epoch,'tid':tid})
    return issues


def frames_from_rows(rows):
    frames=defaultdict(dict)
    for row in rows:
        key=(integer(row,'run_id'),integer(row,'time_ns'))
        stage=integer(row,'stage')
        if stage not in range(3) or stage in frames[key]:
            raise ValueError('duplicate or invalid stage in observation frame')
        frames[key][stage]=row
    if any(set(frame)!={0,1,2} for frame in frames.values()):
        raise ValueError('incomplete observation frame')
    return [(run,timestamp,frames[(run,timestamp)]) for run,timestamp in sorted(frames,key=lambda x:x[1])]


def startup_qualification_issues(controls, by_frame, mode):
    """Replay startup from the snapshots actually consumed by one controller."""
    issues = []
    previous = None
    source = None
    last_observed = 0
    ready = set()
    adaptive = mode not in ('static', 'equal')
    for row in controls:
        health = row['health']
        if health not in ACTIVE_OBSERVATION_HEALTH:
            continue
        run_id, observed = integer(row, 'run_id'), integer(row, 'observed_mono_ns')
        identity = (run_id, integer(row, 'source_pid'))
        frame = by_frame.get((run_id, observed))
        if frame is None:
            # Frame completeness is checked by both callers. Without this
            # frame the next delta would bridge a missing observation.
            previous = None
            continue
        counters = [(integer(frame[i], 'count'), integer(frame[i], 'compute_cpu_ns')) for i in range(3)]
        reset = None
        if previous is None or source != identity:
            reset = 'generation_reset'
        elif observed < last_observed or any(n < old_n or cpu < old_cpu
                for (n,cpu),(old_n,old_cpu) in zip(counters,previous)):
            reset = 'counter_reset'
        if reset or health in ('generation_reset', 'counter_reset'):
            ready.clear()
            # Source start ticks are absent from the CSV. A different frame
            # can represent a new generation despite a matching PID and run ID.
            # Rereading the same immutable producer frame cannot change identity.
            possible_new_source = health == 'generation_reset' and observed != last_observed
            if health != reset and not possible_new_source:
                issues.append({'code':'controller_startup_reset_mismatch','epoch':integer(row,'epoch'),
                               'health':health,'expected_reset':reset})
        else:
            for stage, ((n,cpu), (old_n,old_cpu)) in enumerate(zip(counters,previous)):
                count = n - old_n
                if count > 0 and (not adaptive or 100 <= float(cpu - old_cpu) / float(count) <= 60_000_000_000):
                    ready.add(stage)
            expected = 'healthy' if len(ready) == 3 else 'cold_start'
            if health != expected:
                issues.append({'code':'controller_startup_qualification_mismatch','epoch':integer(row,'epoch'),
                               'health':health,'expected':expected,'unqualified_stages':sorted({0,1,2} - ready)})
        previous, source, last_observed = counters, identity, observed
    return issues


def corroborated_nice_exit(control, stage, frames, expected_count, worker_cpu,
                           ttl_ns=TTL_NS, complete_run=False, confirmation_ns=None):
    """Corroborate a missing readback against the worker's recorded exit.

    A worker can disappear before a nice syscall or between the update and
    readback. Producer frames must show that the final computation completed
    by this apply interval and that the same worker remained finished.
    """
    try:
        letter=STAGES[stage]
        if (not complete_run or expected_count<=0 or control['backend']!='nice' or
                integer(control,'backend_ok')!=1 or control['health'] not in ACTIVE_OBSERVATION_HEALTH or
                control.get('actual_nice_'+letter,'')!='' or
                not control.get('requested_nice_'+letter,'') or
                not -20<=int(control['requested_nice_'+letter])<=19):
            return None
        run_id=integer(control,'run_id');observed=integer(control,'observed_mono_ns')
        begin,end=integer(control,'update_begin_ns'),integer(control,'update_end_ns')
        now=integer(control,'time_ns')
        index=next((i for i,(run,time,_) in enumerate(frames) if (run,time)==(run_id,observed)),None)
        if (index is None or index+1>=len(frames) or not 0<observed<=now<=begin<=end
                or begin-observed>ttl_ns):
            return None
        old_frame=frames[index][2];old=old_frame[stage]
        old_count=integer(old,'count')
        identity=(integer(old,'tid'),integer(old,'start_ticks'))
        if (min(identity)<=0 or integer(old,'runtime_policy')!=0 or integer(old,'actual_cpu')!=worker_cpu
                or not 0<=old_count<=expected_count or any(integer(row,'healthy')!=1 for row in old_frame.values())):
            return None

        following=frames[index+1:]
        next_time=following[0][1]
        # Current controllers keep ticking and log which later frame confirmed
        # the exit. Earlier controllers could wait inside the apply interval.
        confirmation_limit = end
        if confirmation_ns is not None:
            if not observed < confirmation_ns <= begin + NICE_EXIT_GRACE_NS or not any(
                run == run_id and at == confirmation_ns and integer(frame[stage], 'worker_state') == 4
                and integer(frame[stage], 'healthy') == 1 for run, at, frame in following
            ):
                return None
            confirmation_limit = confirmation_ns
        confirmed=next((i for i,(run,at,frame) in enumerate(following)
                        if run==run_id and observed<at<=confirmation_limit
                        and integer(frame[stage],'worker_state')==4
                        and integer(frame[stage],'healthy')==1),None)
        if confirmed is None:
            # Older controllers could log a skip before the observer saw the
            # exit. Require their next frame to prove final-stage progress.
            if (confirmation_ns is not None or integer(old,'worker_state') not in (1,2,3,5)
                    or old_count<expected_count-1):
                return None
        else:
            if integer(old,'worker_state') not in (0,1,2,3,5) or any(
                run!=run_id or (integer(frame[stage],'tid'),integer(frame[stage],'start_ticks'))!=identity
                for run,_,frame in following[:confirmed]
            ):
                return None
            following=following[confirmed:]
        final_run,final_time,final_frame=following[0]
        final=final_frame[stage]
        latest = end + ttl_ns if confirmation_ns is None else confirmation_ns
        if (final_run!=run_id or not observed<final_time<=latest
                or any(integer(row,'healthy')!=1 for row in final_frame.values())):
            return None
        last_sample = integer(final, 'last_sample_ns')
        old_sample = integer(old, 'last_sample_ns')
        if not 0 < last_sample <= end:
            return None
        if old_count<expected_count:
            # The worker timestamps computation before acquiring the state lock
            # to increment its counter. A confirmed exit can show that advance
            # even when the earlier observation saw the old counter.
            if last_sample <= old_sample or (confirmed is None and last_sample < observed):
                return None
        elif last_sample != old_sample:
            return None
        fixed=('cpu_ns','runnable_delay_ns','compute_cpu_ns','last_sample_ns','phase')
        for future_run,_,frame in following:
            worker=frame[stage]
            if (future_run!=run_id or integer(worker,'healthy')!=1 or
                    (integer(worker,'tid'),integer(worker,'start_ticks'))!=identity or
                    integer(worker,'worker_state')!=4 or integer(worker,'os_state')!=ord('X') or
                    integer(worker,'count')!=expected_count or integer(worker,'held')!=0 or
                    integer(worker,'queued')!=0 or integer(worker,'runtime_policy')!=0 or
                    integer(worker,'actual_cpu')!=worker_cpu or
                    any(integer(worker,key)!=integer(final,key) for key in fixed)):
                return None
        return {'epoch':integer(control,'epoch'),'stage':stage,'tid':identity[0],
                'start_ticks':identity[1],'run_id':run_id,'reason':'exit corroborated; no readback measured',
                'requested_nice':int(control['requested_nice_'+letter]),'actual_nice':None,
                'referenced_observation_ns':observed,'referenced_completed_count':old_count,
                'next_observation_ns':next_time,'confirmed_observation_ns':final_time,
                'final_completed_count':expected_count,
                'final_computation_ns':last_sample,'update_begin_ns':begin,'update_end_ns':end,
                'final_computation_relation_to_update':'before_begin' if last_sample<=begin else 'during_update',
                'subsequent_finished_frames':len(following),
                'limit':'The exact exit time and final priority are unlogged; this is a corroborated lifecycle skip, not a successful setpriority/readback measurement.'}
    except (KeyError,ValueError,TypeError,IndexError):
        return None


def check_observations(rows, mode, capacity, worker_cpu):
    """Check saved identities and sampled policy, without claiming continuous sampling."""
    issues=[]
    frames=frames_from_rows(rows)
    runs={run for run,_,_ in frames}
    if len(runs)!=1 or 0 in runs:
        issues.append({'code':'observation_run_identity','run_ids':sorted(runs)})
    policy_available=bool(rows) and all('runtime_policy' in row for row in rows)
    identity_available=bool(rows) and all('start_ticks' in row and 'actual_cpu' in row for row in rows)
    live_stages=set();identities={};previous={}
    expected_policy=0 if mode in ('linux','nice') else 7
    for _,timestamp,frame in frames:
        for key in ('healthy','done','observation_duration_ns'):
            if key in frame[0] and len({row[key] for row in frame.values()})!=1:
                issues.append({'code':'inconsistent_observation_frame','time_ns':timestamp,'field':key})
        for stage,row in frame.items():
            tid=integer(row,'tid');state=integer(row,'worker_state')
            if (not 0<=integer(row,'queued')<=capacity or integer(row,'held') not in (0,1)
                    or state not in range(6) or integer(row,'healthy') not in (0,1)
                    or integer(row,'done') not in (0,1)):
                issues.append({'code':'invalid_observation_state','time_ns':timestamp,'stage':stage})
            if integer(row,'last_sample_ns')>timestamp:
                # The frame clock precedes acquisition of the authoritative state
                # lock. Computation can finish during that acquisition interval.
                duration=integer(row,'observation_duration_ns') if 'observation_duration_ns' in row else 0
                if integer(row,'last_sample_ns')>timestamp+duration:
                    issues.append({'code':'future_computation_sample','time_ns':timestamp,'stage':stage})
            if not tid:
                if state!=0:
                    issues.append({'code':'unregistered_active_worker','stage':stage})
                continue
            if state not in (0,4):
                live_stages.add(stage)
            if identity_available:
                identity=(tid,integer(row,'start_ticks'))
                if identity[1]<=0 or stage in identities and identities[stage]!=identity:
                    issues.append({'code':'worker_identity_changed','stage':stage})
                identities[stage]=identity
                if state not in (0,4) and integer(row,'actual_cpu')!=worker_cpu:
                    issues.append({'code':'worker_observed_wrong_cpu','stage':stage})
            if policy_available:
                policy=integer(row,'runtime_policy')
                # Baseline must never report SCHED_EXT, even in a cached final row.
                if (mode in ('linux','nice') and policy==7 or
                        state not in (0,4) and policy!=expected_policy):
                    issues.append({'code':'wrong_worker_policy','tid':tid,'policy':policy})
            old=previous.get(stage)
            if old:
                for field in ('cpu_ns','runnable_delay_ns','count','compute_cpu_ns'):
                    if integer(row,field)<integer(old,field):
                        issues.append({'code':'observation_counter_regressed','stage':stage,'field':field})
            previous[stage]=row
    if frames and any(integer(row,'done')!=1 or integer(row,'worker_state')!=4 for row in frames[-1][2].values()):
        issues.append({'code':'terminal_observation_missing'})
    complete=live_stages=={0,1,2}
    if not complete:
        issues.append({'code':'live_worker_observation_missing','observed_stages':sorted(live_stages)})
    return issues,policy_available and complete,identity_available and complete


def summarize_observations(rows, capacity, begin_ns, end_ns):
    frames=frames_from_rows(rows)
    counts=Counter()
    queue=[{'max':0,'sampled_full_ns':0,'sampled_occupied_ns':0} for _ in range(3)]
    worker_states=[Counter() for _ in range(3)]
    durations=[]
    max_runnable=0
    for index,(run,timestamp,frame) in enumerate(frames):
        next_time=frames[index+1][1] if index+1<len(frames) and frames[index+1][0]==run else timestamp
        dwell=max(0,min(end_ns,next_time)-max(begin_ns,timestamp))
        runnable=sum(integer(frame[stage],'os_state')==ord('R') and integer(frame[stage],'worker_state')!=4 for stage in range(3))
        if dwell or begin_ns<=timestamp<=end_ns:
            max_runnable=max(max_runnable,runnable)
        counts[runnable]+=dwell
        if 'observation_duration_ns' in frame[0]:
            durations.append(integer(frame[0],'observation_duration_ns')/1000)
        for stage,row in frame.items():
            if dwell or begin_ns<=timestamp<=end_ns:
                queue[stage]['max']=max(queue[stage]['max'],integer(row,'queued'))
            if integer(row,'queued')>=capacity:
                queue[stage]['sampled_full_ns']+=dwell
            if integer(row,'queued')>0:
                queue[stage]['sampled_occupied_ns']+=dwell
            worker_states[stage][integer(row,'worker_state')]+=dwell
    totals=[]
    for stage in range(3):
        selected=[row for row in rows if integer(row,'stage')==stage and integer(row,'tid')>0]
        if not selected:
            totals.append(None)
            continue
        first,last=selected[0],selected[-1]
        totals.append({'stage':stage,'tid':integer(last,'tid'),'cpu_ns_final':integer(last,'cpu_ns'),
                       'cpu_ns_observed_delta':integer(last,'cpu_ns')-integer(first,'cpu_ns'),
                       'runnable_delay_ns_final':integer(last,'runnable_delay_ns'),
                       'runnable_delay_ns_observed_delta':integer(last,'runnable_delay_ns')-integer(first,'runnable_delay_ns'),
                       'compute_cpu_ns':integer(last,'compute_cpu_ns'),'completed_stage_count':integer(last,'count')})
    covered=sum(counts.values())
    return {'frames':len(frames),'interval_ns':[begin_ns,end_ns],
            'sampled_interval_covered_ns':covered,
            'sampled_interval_coverage_fraction':covered/(end_ns-begin_ns) if end_ns>begin_ns else None,
            'observation_gap_ms':summary((b[1]-a[1])/1e6 for a,b in zip(frames,frames[1:]) if a[0]==b[0]),
            'healthy_frame_fraction':sum(all(integer(r,'healthy')==1 for r in frame.values()) for _,_,frame in frames)/len(frames) if frames else None,
            'queues':queue,'simultaneous_runnable_max':max_runnable,
            'sampled_runnable_count_dwell_ns':dict(counts),'sampled_two_or_more_runnable_fraction':sum(v for k,v in counts.items() if k>=2)/covered if covered else None,
            'sampled_worker_state_dwell_ns':[dict(c) for c in worker_states],
            'worker_totals':totals,'observation_duration_us':summary(durations),
            'dwell_method':'Zero-order hold between observations, clipped to offered-work interval; not exact transition timing.'}


def cpu_at(points, timestamp):
    points=sorted(points)
    times=[p[0] for p in points]
    if not points or timestamp<times[0] or timestamp>times[-1]:
        return None
    index=bisect_right(times,timestamp)
    if index==len(points):return points[-1][1]
    t0,y0=points[index-1];t1,y1=points[index]
    if t1==t0:return y1
    return y0+(y1-y0)*(timestamp-t0)/(t1-t0)


def service_diagnostics(arrivals, observations, controls, events, end_ns):
    boundaries=[]
    for row in arrivals:
        phase=integer(row,'phase')
        if not boundaries or boundaries[-1][0]!=phase:
            boundaries.append((phase,integer(row,'intended_ns')))
    results=[]
    for index,(phase,start) in enumerate(boundaries):
        end=boundaries[index+1][1] if index+1<len(boundaries) else end_ns
        cpu=[]
        for stage in range(3):
            points=[(integer(r,'time_ns'),integer(r,'cpu_ns')) for r in observations if integer(r,'stage')==stage]
            lo,hi=cpu_at(points,start),cpu_at(points,end)
            cpu.append(None if lo is None or hi is None else hi-lo)
        total=sum(cpu) if all(x is not None for x in cpu) else None
        selected=[r for r in controls if start<=integer(r,'time_ns')<end]
        kernel_runtime=[0,0,0];weighted=[0,0,0]
        for event in events:
            stage=integer(event,'stage')
            if stage not in range(3):continue
            duration=max(0,min(end,integer(event,'stop_ns'))-max(start,integer(event,'start_ns')))
            kernel_runtime[stage]+=duration;weighted[stage]+=duration*integer(event,'effective_weight')
        results.append({'arrival_phase':phase,'interval_ns':[start,end],'cpu_service_ns':cpu,
                        'cpu_service_share':[x/total for x in cpu] if total else None,
                        'mean_requested_weights':[sum(integer(r,'weight_'+s) for r in selected)/len(selected) for s in STAGES] if selected else None,
                        'kernel_elapsed_runtime_ns':kernel_runtime,
                        'runtime_weighted_mean_effective_weight':[weighted[i]/kernel_runtime[i] if kernel_runtime[i] else None for i in range(3)]})
    return {'by_arrival_phase':results,'interpretation':'Descriptive association only. Blocking changes runnable demand; normalized weights are not predicted CPU shares here. Kernel elapsed runtime and thread CPU accounting are distinct measurements.'}


def analyze_run(run):
    run=Path(run)
    receipt=json.loads((run/'verification.json').read_text())
    config=receipt['configuration'];mode=receipt['mode']
    issues=[];limitations=[]
    inputs=['verification.json','manifest.csv','requests.arrivals.csv','requests.completions.csv','weights.csv','requests.observations.csv','controller.log','benchmark.log','state.jsonl']
    controls=read_rows(run/'weights.csv');observations=read_rows(run/'requests.observations.csv')
    arrivals=read_rows(run/'requests.arrivals.csv')
    completion=analyze(run/'manifest.csv',run/'requests.arrivals.csv',run/'requests.completions.csv',
                       observation_end_ns=receipt.get('observation_end_ns'),expected_manifest_sha256=receipt.get('manifest_sha256'))
    if completion['status']!='complete':issues.append({'code':'trace_not_complete','status':completion['status']})
    if receipt.get('error') is not None or not receipt.get('cleanup_passed'):issues.append({'code':'run_or_cleanup_failed'})
    if (receipt.get('benchmark_exit')!=0 or receipt.get('controller_exit')!=0 or
            mode not in ('linux','nice') and receipt.get('loader_exit')!=0 or
            any(receipt.get('forced_'+name+'_kill') for name in ('benchmark','controller','loader'))):
        issues.append({'code':'non_orderly_process_exit'})
    static=tuple(int(x) for x in config.get('static','1000,1000,1000').split(','))
    controller_log=(run/'controller.log').read_text()
    benchmark_log=run/'benchmark.log'
    observed_cpu=observer_accounting(benchmark_log.read_text() if benchmark_log.exists() else '')
    if observed_cpu is None:
        limitations.append('Final observer thread CPU accounting was not captured; acquisition duration alone is not full observer cost.')
    if not benchmark_log.exists():
        inputs.remove('benchmark.log')
    timing = re.findall(r'^\[bpos-controller\] mode=\w+ backend=\w+ interval_ms=(\d+) observation_ttl_ms=(\d+)(?=\s|$)',
                        controller_log, re.MULTILINE)
    if timing != [(str(CONTROL_INTERVAL_MS), str(TTL_NS // 1_000_000))]:
        issues.append({'code':'controller_timing_configuration_mismatch','recorded_ms':timing})
    issues.extend(check_controls(controls,mode,static,TTL_NS))
    frames=frames_from_rows(observations)
    observation_issues,runtime_policy,worker_identity=check_observations(
        observations,mode,int(config['capacity']),int(config['worker_cpu']))
    issues.extend(observation_issues)
    by_frame={(run_id,time):frame for run_id,time,frame in frames}
    issues.extend(startup_qualification_issues(controls, by_frame, mode))
    nice_lifecycle_skips=[]
    nice_exit_confirmations={}
    if mode=='nice':
        for line in controller_log.splitlines():
            if not line.startswith('[bpos-controller] nice_exit_confirmed'):
                continue
            match=re.fullmatch(r'\[bpos-controller\] nice_exit_confirmed epoch=(\d+) stage=(\d+) observed_mono_ns=(\d+)',line)
            if match is None:
                issues.append({'code':'malformed_nice_exit_confirmation'})
                continue
            epoch,stage,at=map(int,match.groups())
            if (epoch,stage) in nice_exit_confirmations:
                issues.append({'code':'duplicate_nice_exit_confirmation','epoch':epoch,'stage':stage})
            nice_exit_confirmations[epoch,stage]=at
    complete_for_nice_exit=(completion['status']=='complete' and receipt.get('cleanup_passed') is True
        and receipt.get('error') is None and receipt.get('benchmark_exit')==0 and receipt.get('controller_exit')==0
        and not any(receipt.get('forced_'+name+'_kill') for name in ('benchmark','controller'))
        and bool(controls) and controls[-1]['health']=='terminal'
        and any(cmd and Path(cmd[0]).name=='bpos-benchmark' and '--require-controller' in cmd for cmd in receipt.get('commands',[])))
    tid_to_stage={}
    for row in observations:
        tid,stage=integer(row,'tid'),integer(row,'stage')
        if tid:
            if tid in tid_to_stage and tid_to_stage[tid]!=stage:issues.append({'code':'ambiguous_worker_tid','tid':tid})
            tid_to_stage[tid]=stage
    for row in controls:
        frame=by_frame.get((integer(row,'run_id'),integer(row,'observed_mono_ns')))
        if frame:
            for stage, source in frame.items():
                fields = mismatched_snapshot_inputs(row, stage, source)
                if fields:
                    issues.append({'code':'controller_snapshot_input_mismatch','epoch':integer(row,'epoch'),
                                   'stage':stage,'fields':fields})
        if row['health'] in ACTIVE_OBSERVATION_HEALTH or row['health']=='terminal':
            if not frame or any(integer(o,'healthy')!=1 for o in frame.values()):
                issues.append({'code':'controller_observation_not_verified','epoch':integer(row,'epoch')})
            elif row['health']=='terminal' and any(integer(o,'done')!=1 for o in frame.values()):
                issues.append({'code':'controller_terminal_not_verified','epoch':integer(row,'epoch')})
            elif mode=='nice':
                for stage in range(3):
                    o=frame[stage]
                    if integer(o,'worker_state')!=4:
                        if integer(o,'tid')==0 or ('start_ticks' in o and integer(o,'start_ticks')==0) or row.get('actual_nice_'+STAGES[stage],'')=='':
                            confirmation_ns=nice_exit_confirmations.pop((integer(row,'epoch'),stage),None)
                            skip=corroborated_nice_exit(row,stage,frames,
                                completion.get('coverage',{}).get('expected_requests',0),
                                int(config['worker_cpu']),TTL_NS,complete_for_nice_exit,confirmation_ns)
                            if skip is None:
                                issues.append({'code':'nice_identity_or_readback_missing','stage':stage,'epoch':integer(row,'epoch')})
                            else:
                                nice_lifecycle_skips.append(skip)
    for epoch,stage in nice_exit_confirmations:
        issues.append({'code':'unmatched_nice_exit_confirmation','epoch':epoch,'stage':stage})
    if not runtime_policy:limitations.append('Worker policy was not captured; command configuration and scheduler state alone are weaker evidence.')
    if not worker_identity:limitations.append('Worker start ticks or actual CPU were not captured; TID-only attribution cannot rule out reuse.')
    states=[json.loads(line) for line in (run/'state.jsonl').read_text().splitlines()]
    expected_state={'state':'disabled','ops':None} if mode in ('linux','nice') else {'state':'enabled','ops':'bpos'}
    if not states or any(any(row[key]!=value for key,value in expected_state.items()) for row in states):issues.append({'code':'scheduler_state_mismatch'})
    commands=receipt.get('commands',[])
    benchmark_commands=[cmd for cmd in commands if cmd and Path(cmd[0]).name=='bpos-benchmark']
    if len(benchmark_commands)!=1 or ('--sched-ext' in benchmark_commands[0]) != (mode not in ('linux','nice')):
        issues.append({'code':'worker_enrollment_command_mismatch'})
    terminal_ack=bool(len(benchmark_commands)==1 and '--require-controller' in benchmark_commands[0]
                      and receipt.get('benchmark_exit')==0 and receipt.get('controller_exit')==0)
    if not terminal_ack:limitations.append('Benchmark did not require the terminal controller acknowledgment; legacy completion lacks that lifecycle proof.')
    expected_mode='Full' if mode in ('linux','nice') else mode.capitalize()
    found_modes=re.findall(r'\[bpos-controller\] mode=(\w+)',controller_log)
    if found_modes != [expected_mode]:issues.append({'code':'controller_mode_not_verified','modes':found_modes})
    frozen_match=re.search(r'frozen=\[([^\]]+)\]',controller_log)
    frozen_actual=[float(x) for x in frozen_match.group(1).split(',')] if frozen_match else None
    frozen_expected=[float(x) for x in config.get('frozen','1,1,1.5').split(',')]
    if mode=='frozen' and frozen_actual!=frozen_expected:issues.append({'code':'frozen_configuration_mismatch'})
    static_match=re.search(r'static=\[([^\]]+)\]',controller_log)
    if mode=='static' and (not static_match or tuple(int(x) for x in static_match.group(1).split(','))!=static):
        issues.append({'code':'static_configuration_mismatch'})
    healthy = [row for row in controls if row['health'] == 'healthy']
    events=[];counts={};kernel_verified=False
    if (run/'kernel.csv').exists():
        inputs+=['kernel.csv','loader.log'];events=read_rows(run/'kernel.csv')
        issues.extend(check_kernel(events,controls,tid_to_stage,int(config['worker_cpu'])))
        matches=re.findall(r'enqueue_callbacks=(\d+) running_callbacks=(\d+) dispatch_callbacks=(\d+) moved=(\d+) stopping_callbacks=(\d+) event_drops=(\d+) storage_failures=(\d+) bypass_running=(\d+)',(run/'loader.log').read_text())
        counts=dict(zip(['enqueue','running','dispatch','moved','stopping','event_drops','storage_failures','bypass_running'],map(int,matches[-1]))) if matches else {}
        if counts.get('event_drops')!=0 or counts.get('storage_failures')!=0 or counts.get('stopping')!=len(events):issues.append({'code':'incomplete_kernel_diagnostics','counters':counts,'events':len(events)})
        healthy_epochs = {integer(row, 'epoch') for row in healthy}
        consumed_stages = {integer(event, 'stage') for event in events
                           if integer(event, 'reason') == 0 and integer(event, 'epoch') in healthy_epochs}
        missing_stages = sorted(set(range(len(STAGES))) - consumed_stages)
        if missing_stages:
            issues.append({'code':'valid_kernel_consumption_missing','missing_healthy_stages':missing_stages})
        kernel_verified=bool(events) and bool(counts)
    elif mode not in ('linux','nice'):
        if config.get('diagnostics'):issues.append({'code':'requested_kernel_diagnostics_missing'})
        limitations.append('Kernel consumption was not recorded; this run cannot independently verify live BPF controls.')
    start=min((integer(r,'intended_ns') for r in arrivals),default=0)
    finished = {integer(r,'id'):integer(r,'finished_ns') for r in read_rows(run/'requests.completions.csv')}
    end=max(finished.values()) if completion['status']=='complete' else receipt.get('observation_end_ns',start)
    observer=summarize_observations(observations,int(config['capacity']),start,end)
    observer['sched_schedstats_setting']=receipt.get('schedstats_during')
    delay_verified=all(total and total['runnable_delay_ns_observed_delta']>0 for total in observer['worker_totals'])
    observer['positive_runnable_delay_observed_each_stage']=delay_verified
    observer['runnable_delay_interpretation']='Per-task schedstat counters are sampled unlocked and can lag task updates. CONFIG_SCHED_INFO can collect run delay while sched_schedstats=0; positive recorded deltas establish collection for this trial.'
    if not delay_verified:limitations.append('Not every stage recorded positive runnable-delay growth; collection is not independently demonstrated for all stages.')
    if not observer['observation_duration_us']['count']:limitations.append('Observation acquisition duration was not captured in this older trace.')
    stage_transitions=[]
    leaders = {}
    for arrival in arrivals:
        leaders.setdefault(integer(arrival,'phase'), arrival)
    for stage in range(3):
        filename=f'requests.stage-{stage}.csv'
        if not (run/filename).exists():issues.append({'code':'stage_transition_file_missing','stage':stage});continue
        inputs.append(filename)
        stage_rows=read_rows(run/filename)
        if [integer(row,'phase') for row in stage_rows]!=list(leaders):
            issues.append({'code':'incomplete_stage_phase_sequence','stage':stage})
        for row in stage_rows:
            original=leaders.get(integer(row,'phase'))
            if not stage_event_matches(row,stage,original,finished):
                issues.append({'code':'stage_transition_invalid','stage':stage});continue
            stage_transitions.append({'stage':stage,'phase':integer(row,'phase'),'request_id':integer(row,'id'),
                                      'observed_ns':integer(row,'observed_ns'),'arrival_ns':integer(original,'intended_ns'),
                                      'lag_ms':(integer(row,'observed_ns')-integer(original,'intended_ns'))/1e6})
    if not healthy:issues.append({'code':'healthy_controller_coverage_missing'})
    cpu_match=re.findall(r'ticks=(\d+) cpu_ms=([0-9.]+) total_update_us=([0-9.]+)',controller_log)
    controller_cpu={'ticks':int(cpu_match[-1][0]),'cpu_ms':float(cpu_match[-1][1]),'total_update_us':float(cpu_match[-1][2])} if cpu_match else None
    if controller_cpu is None:issues.append({'code':'controller_final_accounting_missing'})
    if not controls or controls[-1]['health']!='terminal' or sum(row['health']=='terminal' for row in controls)!=1:
        issues.append({'code':'terminal_health_missing'})
    cleanup=re.findall(r'backend=(\w+) cleanup=ok epoch=(\d+)',controller_log)
    if len(cleanup)!=1 or not controls or cleanup[0]!=(controls[-1]['backend'],str(integer(controls[-1],'epoch')+1)):
        issues.append({'code':'backend_cleanup_not_verified'})
    if controller_cpu is not None and controls and controller_cpu['ticks']!=len(controls):
        issues.append({'code':'controller_tick_accounting_mismatch'})
    passed=not issues
    # Keep correctness separate from completeness of optional diagnostics.
    return {'schema':'bpos-integration-analysis-v1','passed':passed,
            'analysis_revision':'verified-controller-startup-qualification-v9',
            'full_integration_verified':passed and runtime_policy and worker_identity and terminal_ack and delay_verified and (mode in ('linux','nice') or kernel_verified),
            'mode':mode,'issues':issues,'limitations':limitations,
            'input_sha256':{name:hashlib.sha256((run/name).read_bytes()).hexdigest() for name in inputs},
            'manifest_sha256':receipt.get('manifest_sha256'),'completion':completion,
            'health_counts':dict(Counter(row['health'] for row in controls)),
            'nice_lifecycle_skips':nice_lifecycle_skips,
            'healthy_output_vectors':len({weights(row) for row in healthy}),
            'first_healthy_ns':integer(healthy[0],'time_ns') if healthy else None,
            'static_weights_on_qualified_ticks':list(static) if mode=='static' else None,
            'static_startup_semantics':'Equal until a fresh generation and new stage samples qualify; configured static weights then remain fixed. Terminal/fault fallback is equal.' if mode=='static' else None,
            'frozen_multiplier':frozen_actual if mode=='frozen' else None,
            'frozen_semantics':'Configured queue multipliers stay constant; service-cost estimation and weight smoothing still adapt.' if mode=='frozen' else None,
            'runtime_worker_policy_recorded':runtime_policy,'runtime_worker_identity_recorded':worker_identity,
            'terminal_acknowledgment_required_and_completed':terminal_ack,'kernel_consumption_recorded':kernel_verified,
            'kernel_event_count':len(events),'kernel_counters':counts,'kernel_fallback_reasons':dict(Counter(integer(e,'reason') for e in events)),
            'observer':observer,'stage_transitions':stage_transitions,
            'service':service_diagnostics(arrivals,observations,controls,events,end),
            'controller_accounting':controller_cpu,
            'observer_accounting':observed_cpu,
            'controller_tick_gap_ms':summary(gap/1e6 for gap in controller_tick_gaps(controls)),
            'controller_cpu_ns_recorded':integer(controls[-1],'controller_cpu_ns') if controls else None,
            'map_update_us':summary(float(r['map_update_us']) for r in controls),
            'backend_update_us':summary(float(r['backend_update_us']) for r in controls),
            'observation_age_ms':summary(float(r['observation_age_ms']) for r in controls if r['health']=='healthy')}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:
        result=analyze_run(args.run)
    except (OSError,ValueError,KeyError,TypeError,csv.Error) as error:
        result={'schema':'bpos-integration-analysis-v1','passed':False,'full_integration_verified':False,
                'issues':[{'code':'analysis_input_error','detail':str(error)}]}
    with args.output.open('x') as stream:
        json.dump(result,stream,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'passed':result['passed'],'full_integration_verified':result['full_integration_verified'],'issues':len(result['issues']),'output':str(args.output)}))
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
