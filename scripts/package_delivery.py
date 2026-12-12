#!/usr/bin/env python3
"""Create a local delivery bundle from completed, unchanged evidence.

Run only after experiments, report compilation, and a real demo_capture run
finish. This does not run workloads, publish, certify report content, or create
a Zoom recording. Example (all paths must already exist except --output):
  python3 scripts/package_delivery.py --report-build output/final-report/build-FINAL \
    --demo results/demo/rehearsal-FINAL --evaluation results/m5-evaluation-003 \
    --output output/delivery-NEW

Source contains Git-listed tracked/untracked files plus the report source;
ignored build artifacts, results, other output, credentials by path, and
symlinks are excluded. Evidence contains all eligible results files, including
failed attempts. Nested historical archives remain opaque and unchanged;
filename/private-key screening is not a general secret audit. Review before
sharing is an explicit external gate. Partial output is retained on failure.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile

from analyze_pipeline import verify_metric_input_hashes
from run_campaign import calibration_issue

ROOT = Path(__file__).resolve().parent.parent
REPORT_SOURCE = ROOT / 'output/final-report/source'
CHUNK = 1024 * 1024
PRIVATE_KEY = re.compile(rb'-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----')
SHA = re.compile(r'[0-9a-f]{64}')
SAFE_ID = re.compile(r'[A-Za-z0-9_-]+')
VISUAL_REVIEW_METHOD = 'Rendered PNG inspection; user technical review remains pending'
BUILD_PARTS = {'.git', 'target', '__pycache__', '.venv', 'venv', '.pytest_cache', '.mypy_cache'}
SECRET_PARTS = {'.ssh', '.aws', '.azure', '.gnupg', '.kube', 'credentials', 'secrets'}
SECRET_NAMES = {'.netrc', '.npmrc', '.pypirc', '.git-credentials', 'credentials.json',
                'credentials', 'kubeconfig', 'token.json', 'tokens.json'}


def require(value, message):
    if not value:
        raise ValueError(message)


def utc():
    return datetime.now(timezone.utc).isoformat()


def reject_nonfinite(value):
    raise ValueError(f'nonfinite JSON constant: {value}')


def save(path, value):
    # Only used inside the newly created, privately owned output directory.
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def safe_name(value):
    require(isinstance(value, str) and value and '\\' not in value
            and not any(ord(c) < 32 or ord(c) == 127 for c in value), 'unsafe member name')
    relative = PurePosixPath(value)
    require(not relative.is_absolute() and '..' not in relative.parts
            and relative.as_posix() == value and value != '.', 'unsafe relative path')
    return relative


def no_symlinks(path):
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            require(not item.is_symlink(), f'symlink is not an input/output path: {item}')


def input_dir(value, base):
    path = Path(os.path.abspath(value.expanduser()))
    no_symlinks(path)
    require(path.is_dir() and path.is_relative_to(base) and path != base,
            f'expected an existing directory below {base}: {path}')
    return path


def child(base, value):
    path = base / safe_name(value)
    no_symlinks(path)
    require(path.is_relative_to(base), 'path escapes input directory')
    return path


def signature(path):
    no_symlinks(path)
    result = path.lstat()
    require(stat.S_ISREG(result.st_mode), f'input is not a regular file: {path}')
    return (result.st_dev, result.st_ino, result.st_size, result.st_mtime_ns,
            result.st_ctime_ns, result.st_mode)


def credential_path(relative):
    parts = [p.lower() for p in relative.parts]
    name = parts[-1]
    return (bool(set(parts) & SECRET_PARTS) or name in SECRET_NAMES
            or name.startswith(('.env', 'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa'))
            or name.endswith(('.pem', '.key', '.p12', '.pfx', '.keystore'))
            or ('service_account' in name and name.endswith('.json')))


class HashingStream:
    def __init__(self, stream, name):
        self.stream, self.name = stream, name
        self.hash = hashlib.sha256()
        self.count, self.tail = 0, b''

    def read(self, size=-1):
        value = self.stream.read(size)
        require(not PRIVATE_KEY.search(self.tail + value),
                f'private-key marker found; refuse packaging: {self.name}')
        self.tail = (self.tail + value)[-128:]
        self.hash.update(value)
        self.count += len(value)
        return value


class StableInputs:
    """Read regular repository files; reject identity/content changes at reuse."""
    def __init__(self):
        self.signatures, self.hashes = {}, {}

    def remember(self, path):
        require(path.is_relative_to(ROOT), f'input outside checkout: {path}')
        now = signature(path)
        previous = self.signatures.setdefault(path, now)
        require(previous == now, f'input changed: {path.relative_to(ROOT)}')
        return now

    @contextmanager
    def open(self, path):
        expected = self.remember(path)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as raw:
            actual = os.fstat(raw.fileno())
            require((actual.st_dev, actual.st_ino, actual.st_size, actual.st_mtime_ns,
                     actual.st_ctime_ns, actual.st_mode) == expected,
                    f'input changed before open: {path}')
            # Parent-directory swaps cannot redirect this open outside the repo.
            require(Path(f'/proc/self/fd/{raw.fileno()}').resolve().is_relative_to(ROOT),
                    'opened input escaped checkout')
            stream = HashingStream(raw, str(path.relative_to(ROOT)))
            yield stream
            require(stream.count == expected[2], f'incomplete input read: {path}')
            self.remember(path)
            after = os.fstat(raw.fileno())
            require((after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                     after.st_ctime_ns, after.st_mode) == expected, f'input changed while reading: {path}')
            actual_hash = stream.hash.hexdigest()
            prior = self.hashes.setdefault(path, actual_hash)
            require(prior == actual_hash, f'input bytes changed: {path}')

    def digest(self, path):
        self.remember(path)
        if path not in self.hashes:
            with self.open(path) as stream:
                while stream.read(CHUNK):
                    pass
        return self.hashes[path]

    def check(self, path, expected):
        require(isinstance(expected, str) and SHA.fullmatch(expected), 'invalid recorded SHA-256')
        require(self.digest(path) == expected, f'recorded hash mismatch: {path.relative_to(ROOT)}')

    def read(self, path):
        require(self.remember(path)[2] <= 64 * CHUNK, f'metadata file exceeds 64 MiB: {path}')
        with self.open(path) as stream:
            return stream.read()

    def json(self, path):
        return json.loads(self.read(path), parse_constant=reject_nonfinite)


def verify_run(reader, directory, integration_path=None):
    receipt = reader.json(directory / 'verification.json')
    integration = reader.json(integration_path or directory / 'integration.json')
    analysis = reader.json(directory / 'analysis.json')
    require(receipt.get('passed') is True and receipt.get('cleanup_passed') is True,
            f'failed lifecycle: {directory}')
    require(receipt.get('benchmark_exit') == 0 and receipt.get('controller_exit') == 0
            and receipt.get('loader_exit') in (None, 0), f'nonzero process exit: {directory}')
    require(not any(receipt.get(f'forced_{name}_kill') for name in ('benchmark', 'controller', 'loader'))
            and not receipt.get('cleanup_errors') and not receipt.get('remaining_pins')
            and receipt.get('after') == {'state': 'disabled', 'ops': None}, f'unclean run: {directory}')
    require(integration.get('passed') is True and not integration.get('issues'),
            f'failed integration: {directory}')
    require(analysis.get('status') == 'complete' and analysis.get('valid_trace') is True
            and analysis.get('drained') is True, f'incomplete trace: {directory}')
    for name, expected in integration['input_sha256'].items():
        reader.check(child(directory, name), expected)
    verify_metric_input_hashes(directory, receipt, analysis['input_sha256'], reader.digest)
    return receipt, integration


def evaluation_gate(reader, directory):
    plan = reader.json(directory / 'plan.json')
    status = reader.json(directory / 'campaign-status.json')
    digest = reader.digest(directory / 'plan.json')
    require(reader.read(directory / 'plan.sha256').decode().split()[0] == digest
            and status.get('plan_sha256') == digest, 'evaluation plan identity mismatch')
    specs, records = plan['runs'], status.get('records', [])
    require(plan.get('schema') == 'bpos-campaign-v1' and plan.get('role') == 'evaluation'
            and plan.get('frozen_before_execution') is True, 'not a frozen evaluation plan')
    issue = calibration_issue(plan.get('calibration_constants'), plan.get('binary_sha256'))
    require(not issue, issue)
    require(len(specs) == 630 and status.get('complete') is True and not status.get('failed_run')
            and len(records) == 630, 'evaluation must have all 630 planned passing runs')
    ids = [s['id'] for s in specs]
    require(len(set(ids)) == 630 and all(isinstance(i, str) and SAFE_ID.fullmatch(i) for i in ids)
            and [r['id'] for r in records] == ids, 'evaluation IDs/order differ from plan')
    for group in ('binary_sha256', 'runner_source_sha256'):
        for name, expected in plan[group].items():
            reader.check(child(ROOT, name), expected)
    for spec, record in zip(specs, records):
        require(record.get('passed') is True, f'failed campaign record: {spec["id"]}')
        run = directory / 'runs' / spec['id']
        reader.check(run / 'verification.json', record['receipt_sha256'])
        reader.check(run / 'integration.json', record['integration_sha256'])
        receipt, integration = verify_run(reader, run)
        required = {k: plan['configuration'][k] for k in ('capacity', 'worker_cpu', 'control_cpu', 'timeout')}
        required.update({k: spec[k] for k in ('mode', 'static', 'frozen', 'diagnostics')})
        require(all(receipt['configuration'].get(k) == v for k, v in required.items()),
                f'run configuration differs: {spec["id"]}')
        require(receipt.get('manifest_sha256') == spec['manifest_sha256']
                and reader.json(run / 'binary-sha256.json') == plan['binary_sha256'],
                f'run manifest/binaries differ: {spec["id"]}')
        reader.check(child(directory, spec['manifest']), spec['manifest_sha256'])
        reader.check(run / 'manifest.csv', spec['manifest_sha256'])
        require(not spec['diagnostics'] or integration.get('full_integration_verified') is True,
                'diagnostic run lacks its full integration gate')
    return {'directory': str(directory.relative_to(ROOT)), 'plan_sha256': digest,
            'planned_runs': 630, 'verified_runs': 630, 'complete': True,
            'binary_sha256': plan['binary_sha256'], 'runner_source_sha256': plan['runner_source_sha256']}


def validate_visual_review(value, pdf_sha256, page_count):
    """Optional agent inspection is separate from the external user review."""
    if value is None:
        return {'status': 'pending', 'user_technical_review': 'pending'}
    require(isinstance(value, dict) and value.get('passed') is True,
            'present agent visual-review receipt must pass')
    require(value.get('pdf_sha256') == pdf_sha256,
            'agent visual-review receipt identifies a different PDF')
    pages = value.get('reviewed_pages')
    require(isinstance(pages, list) and all(type(page) is int for page in pages)
            and sorted(pages) == list(range(1, page_count + 1)),
            'agent visual review must cover every page exactly once')
    require(value.get('reviewer') == 'Codex', 'agent visual review must identify reviewer Codex')
    require(value.get('method') == VISUAL_REVIEW_METHOD,
            'agent visual review must identify rendered PNG inspection and pending user technical review')
    return {'status': 'complete', 'reviewer': value['reviewer'], 'method': value['method'],
            'pdf_sha256': pdf_sha256, 'reviewed_pages': pages, 'user_technical_review': 'pending'}


def report_gate(reader, directory):
    receipt = reader.json(directory / 'verification.json')
    require(receipt.get('schema') == 'bpos-report-build-v1' and receipt.get('passed') is True
            and receipt.get('source_bytes_unchanged') is True, 'report build did not pass')
    require(reader.json(directory / 'provenance.json') == receipt, 'report provenance differs from receipt')
    count = receipt['page_count']
    require(isinstance(count, int) and 1 <= count <= 5, 'report page count exceeds gate')
    sizes = receipt['page_sizes_points']
    require(set(sizes) == {str(i) for i in range(1, count + 1)}
            and all(abs(v[0] - 612) <= .01 and abs(v[1] - 792) <= .01 for v in sizes.values()),
            'report pages must be US Letter')
    source = Path(receipt['source'])
    require(source == REPORT_SOURCE / 'main.tex', 'report built from unexpected source')
    sources = reader.json(directory / 'source-sha256.json')
    require('main.tex' in sources and sources, 'report source inventory is absent')
    for name, expected in sources.items():
        reader.check(child(REPORT_SOURCE, name), expected)
        reader.check(child(directory / 'source', name), expected)
    pdf = child(directory, receipt['pdf']['file'])
    reader.check(pdf, receipt['pdf']['sha256'])
    require(reader.read(pdf).startswith(b'%PDF-'), 'report PDF header missing')
    previews = receipt['previews']
    require(len(previews) == count and len({p['file'] for p in previews}) == count,
            'report preview coverage differs from page count')
    for preview in previews:
        reader.check(child(directory, preview['file']), preview['sha256'])
        require(max(preview['dimensions']) == 1400 and min(preview['dimensions']) > 0,
                'unexpected rendered preview dimensions')
    review_path = directory / 'visual-review.json'
    review_present = review_path.exists() or review_path.is_symlink()
    review_data = reader.json(review_path) if review_present else None
    require(not review_present or isinstance(review_data, dict),
            'present visual-review.json must contain a receipt object')
    visual_review = validate_visual_review(review_data, receipt['pdf']['sha256'], count)
    if review_present:
        visual_review.update(receipt_file='visual-review.json', receipt_sha256=reader.digest(review_path))
    return {'directory': str(directory.relative_to(ROOT)), 'page_count': count,
            'pdf_file': receipt['pdf']['file'], 'pdf_sha256': receipt['pdf']['sha256'],
            'source_hashes': sources, 'build_passed': True, 'agent_visual_review': visual_review,
            'visual_review_pending': visual_review['status'] != 'complete', 'user_review_pending': True}


def demo_gate(reader, directory):
    receipt = reader.json(directory / 'verification.json')
    require(receipt.get('schema') == 'bpos-terminal-rehearsal-v1' and receipt.get('passed') is True,
            'a passed live demo_capture receipt is required')
    require(receipt.get('is_zoom_recording') is False and receipt.get('performance_benefit_inferred') is False
            and receipt.get('runner_exit_code') == 0 and receipt.get('analysis_exit_code') == 0
            and receipt.get('owned_children_stopped') is True and receipt.get('sources_unchanged') is True
            and receipt.get('completion_status') == 'complete', 'demo lifecycle/source gates failed')
    _, integration = verify_run(reader, directory / 'run', directory / 'integration.json')
    require(integration.get('full_integration_verified') is True, 'demo lacks full live integration gate')
    for name in ('recording.cast', 'frames.jsonl', 'runner.log', 'integration.json'):
        reader.check(directory / name, receipt['artifact_sha256'][name])
    cast = reader.read(directory / 'recording.cast').splitlines()
    require(len(cast) > 1 and json.loads(cast[0]).get('version') == 2
            and receipt.get('cast_events', 0) > 0, 'demo cast is absent or not asciicast v2')
    return {'directory': str(directory.relative_to(ROOT)), 'live_terminal_rehearsal_passed': True,
            'is_zoom_recording': False, 'receipt_sha256': reader.digest(directory / 'verification.json')}


def package(args):
    require(sys.platform == 'linux' and os.geteuid() != 0, 'run this local packager as the ordinary Linux user')
    report = input_dir(args.report_build, ROOT / 'output')
    demo = input_dir(args.demo, ROOT / 'results')
    evaluation = input_dir(args.evaluation, ROOT / 'results')
    output = Path(os.path.abspath(args.output.expanduser()))
    no_symlinks(output)
    require(output.parent.is_dir() and not output.exists(), 'output must be a new directory with an existing parent')
    require(not any(output.is_relative_to(p) or p.is_relative_to(output)
                    for p in (report, demo, evaluation, REPORT_SOURCE)), 'output overlaps selected inputs')
    require(output != ROOT and not ROOT.is_relative_to(output), 'output cannot contain the checkout')
    output.mkdir(mode=0o700)
    commands, excluded = [], {}
    reader = StableInputs()
    result = {'schema': 'bpos-local-delivery-v1', 'passed': False, 'local_package_complete': False,
              'started_utc': utc(), 'error': None, 'published': False, 'submitted': False,
              'agent_visual_review': 'pending',
              'external_gates': {name: 'pending' for name in ('real_zoom_recording', 'zoom_duration_audio_readability',
                                'instructor_recording_and_repository_access', 'user_report_technical_content_review',
                                'user_review_and_submission')}, 'all_milestones_complete': False}
    save(output / 'DELIVERY_STATUS.json', result)

    def git(arguments):
        argv = ['git', '-C', str(ROOT), *arguments]
        command = {'argv': argv, 'started_utc': utc(), 'exit_code': None}
        commands.append(command)
        completed = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}, timeout=60, check=False)
        command['exit_code'] = completed.returncode
        require(completed.returncode == 0, f'Git command failed: {arguments[0]}')
        return completed.stdout

    def exclude(path, reason):
        excluded[str(path.relative_to(ROOT))] = reason

    def walk(base):
        files = set()
        def inaccessible(error):
            raise error
        for current, dirs, names in os.walk(base, followlinks=False, onerror=inaccessible):
            directory = Path(current)
            if directory == output or (directory / 'DELIVERY_STATUS.json').exists():
                exclude(directory, 'package output'); dirs[:] = []; continue
            for name in dirs[:]:
                p = directory / name
                if p.is_symlink() or credential_path(p.relative_to(ROOT)):
                    exclude(p, 'symlink or credential path'); dirs.remove(name)
            for name in names:
                p = directory / name
                if p.is_symlink() or credential_path(p.relative_to(ROOT)):
                    exclude(p, 'symlink or credential path'); continue
                safe_name(str(p.relative_to(ROOT)))
                require(stat.S_ISREG(p.lstat().st_mode), f'special file is not archivable: {p}')
                files.add(p)
        return files

    def source_files():
        files = set()
        listing = git(['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', '.',
                       ':(exclude)results/**', ':(exclude)output/**'])
        for raw in listing.split(b'\0'):
            if not raw:
                continue
            relative = Path(os.fsdecode(raw))
            safe_name(relative.as_posix())
            p = ROOT / relative
            if (set(relative.parts) & BUILD_PARTS or relative.parts[:2] == ('bpf', 'build')
                    or relative.parts[0] in ('results', 'output') or credential_path(relative)):
                exclude(p, 'build/output/cache/credential path'); continue
            if not p.exists() or p.is_symlink():
                exclude(p, 'deleted path or symlink'); continue
            if output == p or output in p.parents or any((ancestor / 'DELIVERY_STATUS.json').exists()
                                                       for ancestor in p.parents if ancestor != ROOT and ancestor.is_relative_to(ROOT)):
                exclude(p, 'package output'); continue
            require(p.is_file(), f'Git-listed source is not a regular file: {p}')
            no_symlinks(p)
            files.add(p)
        return files | walk(REPORT_SOURCE)

    def source_identity(files):
        head = git(['rev-parse', 'HEAD']).decode().strip()
        names = sorted(str(p.relative_to(ROOT)) for p in files)
        # Include tracked deletions, while applying the same credential/output exclusions.
        changed = [os.fsdecode(p) for p in git(['diff', '--name-only', '-z', 'HEAD']).split(b'\0') if p]
        for name in changed:
            p = Path(name)
            report_source_path = (ROOT / p).is_relative_to(REPORT_SOURCE)
            if not (set(p.parts) & BUILD_PARTS or credential_path(p)
                    or p.parts[0] == 'results' or (p.parts[0] == 'output' and not report_source_path)
                    or p.parts[:2] == ('bpf', 'build')):
                names.append(name)
        names = sorted(set(names))
        diff = git(['diff', '--no-ext-diff', '--no-textconv', '--binary', 'HEAD', '--', *names])
        require(not PRIVATE_KEY.search(diff), 'private-key marker in source diff; refuse packaging')
        status = git(['status', '--porcelain=v1', '-z', '--untracked-files=all', '--', *names])
        return head, status, diff

    def archive(name, files):
        temporary = output / (name + '.partial')
        with temporary.open('xb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw,
                                                       compresslevel=1, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as tar:
                for path in sorted(files):
                    stored = reader.remember(path)
                    item = tarfile.TarInfo(str(path.relative_to(ROOT)))
                    item.size, item.mtime = stored[2], 0
                    item.mode = 0o755 if stored[5] & 0o111 else 0o644
                    with reader.open(path) as stream:
                        tar.addfile(item, stream)
        temporary.rename(output / name)

    def copy(path, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('xb') as target, reader.open(path) as stream:
            while data := stream.read(CHUNK):
                target.write(data)

    try:
        gates = {'evaluation': evaluation_gate(reader, evaluation), 'report': report_gate(reader, report),
                 'demo': demo_gate(reader, demo)}
        source, evidence, report_files = source_files(), walk(ROOT / 'results'), walk(report)
        require(((report / 'visual-review.json') in report_files)
                == ('receipt_file' in gates['report']['agent_visual_review']),
                'visual-review sidecar presence changed after validation')
        require({str(p.relative_to(REPORT_SOURCE)) for p in source if p.is_relative_to(REPORT_SOURCE)}
                == set(gates['report']['source_hashes']), 'current report source inventory differs from build')
        before_identity = source_identity(source)
        for path in source | evidence | report_files:
            reader.remember(path)
        archive('source.tar.gz', source)
        archive('raw-evidence.tar.gz', evidence)
        for path in sorted(report_files):
            copy(path, output / 'report' / path.relative_to(report))
        for name in ('recording.cast', 'frames.jsonl', 'legend.json', 'verification.json', 'integration.json'):
            copy(demo / name, output / 'demo' / name)
        require(source_files() == source and walk(ROOT / 'results') == evidence and walk(report) == report_files,
                'input file membership changed during packaging')
        require(source_identity(source) == before_identity, 'Git HEAD/status/source diff changed during packaging')
        for path in reader.signatures:
            reader.remember(path)
        head, status, diff = before_identity
        (output / 'source-dirty.diff').write_bytes(diff)
        (output / 'source-status.porcelain-z').write_bytes(status)
        save(output / 'source-identity.json', {'git_head': head, 'tracked_diff_present': bool(diff),
             'tracked_or_untracked_source_changes': bool(status), 'dirty_diff_file': 'source-dirty.diff',
             'status_file': 'source-status.porcelain-z', 'scope': 'packaged source paths; archived results have their own identities'})
        inventory = []
        for path in sorted(reader.hashes):
            groups = [name for name, group in [('source', source), ('raw_evidence', evidence),
                                              ('report_build', report_files)] if path in group]
            inventory.append({'path': str(path.relative_to(ROOT)), 'sha256': reader.hashes[path],
                              'bytes': reader.signatures[path][2],
                              'groups': groups or ['validated_only_not_archived']})
        save(output / 'input-file-inventory.json', inventory)
        save(output / 'excluded-paths.json', excluded)
        save(output / 'provenance.json', {'schema': 'bpos-package-provenance-v1', 'gates': gates,
             'packager': str(Path(__file__).resolve().relative_to(ROOT)), 'packager_sha256': reader.digest(Path(__file__).resolve()),
             'python_version': sys.version, 'arguments': {k: str(v) for k, v in vars(args).items()},
             'archive_members': 'Stable repository-relative regular-file paths; sorted; timestamps/owners normalized.',
             'input_stability': 'Same file membership, device/inode/size/mtime/ctime/mode, SHA-256 on every capture, and Git identity before/after.',
             'limitations': ['No performance analysis, tests, PDF compilation, or workload is executed by this packager.',
                            'Credentials are excluded by path and private-key marker screening; opaque historical archives are retained unchanged, not semantically audited.',
                            'No claim of absence of arbitrary embedded secrets; review local material before any sharing.',
                            'Build receipts establish mechanical PDF checks; an optional agent visual-review sidecar is validated separately and does not replace user technical/content review.',
                            'A live terminal rehearsal is not a Zoom recording.']})
        (output / 'EVIDENCE_INDEX.md').write_text(
            '# Local BackpressureOS delivery\n\n'
            f'- Report: `report/{gates["report"]["pdf_file"]}`; source, previews, compiler logs and receipts are under `report/`.\n'
            f'- Agent visual review: {gates["report"]["agent_visual_review"]["status"]}; '
            + ('validated `report/visual-review.json` identifies this PDF and every page.\n'
               if gates['report']['agent_visual_review']['status'] == 'complete'
               else 'no accepted visual-review sidecar is present.\n') +
            '- Source: `source.tar.gz`, `source-identity.json`, `source-dirty.diff`, and the NUL-delimited Git status file.\n'
            '- Raw evidence: `raw-evidence.tar.gz` preserves repository-relative `results/...` paths, including historical failures and interruptions.\n'
            f'- Completed evaluation: `{gates["evaluation"]["directory"]}/plan.json` and `campaign-status.json`; all 630 recorded runs pass the packaging gates.\n'
            '- Current mechanism evidence: `results/post-reboot-backend-001/publication/` and `results/post-reboot-backend-002/steps/` (including `cpu-share.png` and `reanalysis.json`). The first post-reboot allocation failure and its diagnosis remain under `results/post-reboot-backend-001/`.\n'
            '- M3/M4 evidence: `results/m3/correctness-004/`, `results/m3/pilot-002/`, `results/m4-integration-002/`, and `results/m4-calibration-003/`; earlier backend evidence remains under `results/current-backend-001/`.\n'
            '- Final fresh evaluation artifacts: `results/m5-evaluation-003/analysis/`, `report-figures/`, `latency-distributions/`, `diagnostics/`, and `pipeline-trace/`. Their tables, PDFs/PNGs, metadata, and input hashes are retained in the raw archive. Driver completion is `results/study-004/verification.json`; overhead analysis is `results/m5-overhead-001/analysis/`.\n'
            '- Preserved interrupted studies and recovery: `results/m5-evaluation-001/`, `results/m5-evaluation-002/`, `results/m5-evaluation-001-analysis-amendment-001/`, `results/reboot-audit-001/`, and `results/study-002/supervisor-interruption.json`. Their observations are not reused in the fresh study.\n'
            '- External access remains unverified: `results/m6-access-check-001/verification.json` records a read-only GitHub connector 404 and no sharing change.\n'
            '- Live terminal rehearsal: `demo/recording.cast` and receipts; complete underlying run remains in the raw archive. This is not a Zoom recording.\n'
            '- Integrity: `input-file-inventory.json` hashes inputs and labels archived/copied versus validation-only files; `SHA256SUMS` hashes package files except itself. `excluded-paths.json` names omissions.\n\n'
            'This is a local package, not a submission. Zoom recording, audio/readability/duration, instructor access, user report technical/content review, and user review/submission remain external pending gates. No publishing or credentials setup was performed.\n')
        result.update(passed=True, local_package_complete=True, gates=gates,
                      agent_visual_review=gates['report']['agent_visual_review']['status'],
                      source_files=len(source), raw_evidence_files=len(evidence),
                      input_bytes=sum(reader.signatures[p][2] for p in source | evidence | report_files))
    except BaseException as error:
        result['error'] = f'{type(error).__name__}: {error}'
        (output / 'failure.txt').write_text(result['error'] + '\n')
    finally:
        result['finished_utc'] = utc()
        save(output / 'commands.json', commands)
        pending = dict(result)
        if result['passed']:
            pending.update(passed=False, local_package_complete=False, phase='final_checksum_validation')
        save(output / 'DELIVERY_STATUS.json', pending)
    if result['passed']:
        try:
            sums = []
            for path in sorted(p for p in output.rglob('*') if p.is_file()):
                digest = hashlib.sha256()
                before = signature(path)
                with path.open('rb') as stream:
                    while block := stream.read(CHUNK):
                        digest.update(block)
                require(signature(path) == before, 'package output changed during checksum capture')
                sums.append(f'{digest.hexdigest()}  {path.relative_to(output)}\n')
            require(source_files() == source and walk(ROOT / 'results') == evidence and walk(report) == report_files,
                    'input membership changed during final checksum capture')
            require(source_identity(source) == before_identity, 'source changed during final checksum capture')
            for path in reader.signatures:
                reader.remember(path)
            # Final checks issue read-only Git commands; preserve their receipts
            # before hashing commands.json into the final checksum list.
            save(output / 'commands.json', commands)
            sums = [line for line in sums if not line.endswith(('  commands.json\n', '  DELIVERY_STATUS.json\n'))]
            sums.append(f'{hashlib.sha256((output / "commands.json").read_bytes()).hexdigest()}  commands.json\n')
            result['finished_utc'] = utc()
            final_status = (json.dumps(result, indent=2, allow_nan=False) + '\n').encode()
            sums.append(f'{hashlib.sha256(final_status).hexdigest()}  DELIVERY_STATUS.json\n')
            (output / 'SHA256SUMS').write_text(''.join(sorted(sums, key=lambda line: line.split('  ', 1)[1])))
            # Completion is published last. An interrupted checksum capture
            # retains a non-passing status rather than an apparent success.
            temporary_status = output / '.delivery-status-complete.tmp'
            with temporary_status.open('xb') as stream:
                stream.write(final_status)
            temporary_status.replace(output / 'DELIVERY_STATUS.json')
        except BaseException as error:
            result.update(passed=False, local_package_complete=False,
                          error=f'{type(error).__name__}: {error}', finished_utc=utc())
            (output / 'failure.txt').write_text(result['error'] + '\n')
            save(output / 'commands.json', commands)
            save(output / 'DELIVERY_STATUS.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-build', type=Path, required=True)
    parser.add_argument('--demo', type=Path, required=True)
    parser.add_argument('--evaluation', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = package(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f'package_delivery: {error}\n')
    print(json.dumps({'passed': result['passed'], 'output': str(args.output),
                      'external_gates': result['external_gates'], 'error': result['error']}))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
