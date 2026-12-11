# Environment notes

The guest is ARM64 Linux 7.0.0-44-generic with six visible virtual CPUs. The November campaign ran on 7.0.0-43-generic. The workers share guest CPU 1. The producer, observer, controller and finite runner use CPU 0. The study supervisor records the guest load average every 30 seconds on CPU 4 in `guest-load.csv`. No physical Linux test machine was available.

The requested hosted interface was prepared during the held-out campaign, starting around 22:34 UTC on December 10. This involved small source edits, downloading web tooling, and uploading a static page. The web tooling and loopback preview were assigned CPU 5 where invoked with taskset. Guest-wide scheduling and other shared host resources can still affect timings. Animation rendering and visual browser testing were reserved until measured workloads had finished.

VirtualBox's host-side processing cap and the Mac load average cannot be inferred from the guest readings. No host settings were changed by the study.
