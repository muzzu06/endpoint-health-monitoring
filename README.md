# Endpoint Health Monitoring

A small, dependency-free health checker for a single endpoint — the kind of
quick triage a service-desk / L1 technician runs when a user says "my machine
is slow" or "the app won't connect". It collects disk, CPU/memory, process and
service state, DNS/TCP reachability, and recent log errors, then turns them
into a **0–100 health score with every deduction explained**, written out as a
JSON report (for automation) and a self-contained HTML report (for humans).

Built by [Mohammed Muzammil Shariff](https://github.com/muzzu06), IT Support
Specialist, as a portfolio project. **Honesty note:** this was built and tested
for this repository. The demo data is fictional, no employer or client data is
used anywhere, and it is not a deployed fleet-management product — see
[Limitations](#limitations).

## What it checks

| Area | How | Notes |
|---|---|---|
| Disk usage | `shutil.disk_usage` per configured path | Total / used / free / % used |
| CPU | Two `/proc/stat` samples (Linux) | `unknown` where the platform doesn't expose it — never guessed |
| Memory | `/proc/meminfo` (Linux) | Same honest `unknown` fallback |
| Processes | Configured names vs. running process list (`/proc`, else `ps`) | Mark any of them `critical` |
| Services | `systemctl is-active` (Linux/systemd) | Windows: use the PowerShell collector below |
| DNS | `socket.getaddrinfo` per configured host | Addresses + elapsed time |
| TCP | `socket.create_connection` with an explicit timeout | Per-target timeout, elapsed time |
| Log errors | Keyword scan (`ERROR`/`CRITICAL`/`FATAL`, `WARN`) of a text log | Counts + latest error lines |

Everything is Python 3 standard library — no `pip install`, no agent, nothing
to approve with a change board just to run a check.

## Architecture

```mermaid
flowchart LR
    subgraph collect["Collect (endpoint_health/collector.py)"]
        D[Disk] --> S[Snapshot dict]
        C[CPU / memory] --> S
        P[Processes / services] --> S
        N[DNS / TCP checks] --> S
        L[Log scan] --> S
    end
    PS["Windows: scripts/Get-EndpointHealth.ps1<br/>(services, disk, event log)"] -->|snapshot JSON| S
    DEMO["--demo<br/>deterministic fictional data"] --> S
    S --> SCORE["Score (scoring.py)<br/>100 minus explained deductions"]
    SCORE --> JSON["endpoint-health.json"]
    SCORE --> HTML["endpoint-health.html<br/>(single file, inline CSS)"]
    SCORE --> EXIT["Exit code 2 if --fail-under<br/>threshold not met"]
```

The snapshot is the contract between collection and scoring: the Python
collector, the demo data, and the Windows PowerShell script all produce the
same shape, so scoring and reporting never care where the data came from.
Every collector that touches the outside world takes an injectable dependency
(resolver, connector, process lister, …), which is what makes the network
checks unit-testable with mocks instead of a real network.

## Quick start

Requires Python 3.9+. From the project root:

```bash
# 1. See it work immediately with fictional demo data
python3 -m endpoint_health --demo --output-dir reports

# 2. Check this machine (disk + the bundled sample log)
python3 -m endpoint_health --disk-path / --log-file sample_data/sample.log

# 3. Full run from a config file
python3 -m endpoint_health --config config.example.json --output-dir reports

# 4. Ad-hoc checks from flags
python3 -m endpoint_health \
  --disk-path / --critical-process sshd --service ssh \
  --dns-host example.com --tcp example.com:443 \
  --log-file sample_data/sample.log --fail-under 75
```

Open `reports/endpoint-health.html` in a browser, or feed
`reports/endpoint-health.json` to whatever automation you already have.
`--fail-under 75` makes the command exit with code `2` when the score drops
below 75, so a scheduled task / cron job / RMM script can alert on it.

### Windows endpoints

```powershell
# On the Windows machine (PowerShell 5.1+ / 7):
.\scripts\Get-EndpointHealth.ps1 -Services Spooler,wuauserv,WinDefend `
    -CriticalServices WinDefend -EventLogHours 24 `
    -OutputPath .\endpoint-health-windows.json
```

That exports disk usage, CPU/memory, service states, and Critical/Error
events from the System and Application logs as a snapshot JSON. Score and
report it anywhere Python runs:

```bash
python3 -m endpoint_health --snapshot endpoint-health-windows.json --output-dir reports
```

> The PowerShell script is written for Windows and reviewed carefully, but it
> has not been run against a production fleet — test it on a lab machine
> first. Some event logs need an elevated session; the script records that in
> the output instead of silently reporting zero errors.

## Configuration

`config.example.json`:

```json
{
  "disk_paths": ["/"],
  "processes": [
    {"name": "sshd", "critical": true},
    {"name": "cron", "critical": false}
  ],
  "services": [{"name": "ssh", "critical": true}],
  "network": {
    "dns": [{"host": "example.com"}],
    "tcp": [{"host": "example.com", "port": 443, "timeout_seconds": 3}]
  },
  "log_file": "sample_data/sample.log",
  "cpu_sample_seconds": 0.2
}
```

CLI flags (`--disk-path`, `--process`, `--critical-process`, `--service`,
`--critical-service`, `--dns-host`, `--tcp host:port`, `--tcp-timeout`,
`--log-file`) override the matching config sections. Run
`python3 -m endpoint_health --help` for the full list. By default — no config,
no flags — it only checks disk `/`: nothing phones home unless you ask it to.

## Scoring

The score starts at 100. Each problem deducts points and adds a plain-English
reason to the report; per-category caps stop one broken subsystem from being
counted over and over. Checks that could not run are listed as **unknown** and
cost nothing — "not checked" must never look like "healthy".

| Check | Condition | Deduction |
|---|---|---|
| Disk (per path, cap −30 total) | ≥ 70% / ≥ 80% / ≥ 90% full | −5 / −15 / −25 |
| Memory | ≥ 70% / ≥ 80% / ≥ 90% used | −5 / −10 / −20 |
| CPU | ≥ 70% / ≥ 80% / ≥ 90% utilised | −3 / −8 / −15 |
| Critical process/service down | each, cap −30 | −15 |
| Non-critical process/service down | each, cap −10 | −5 |
| DNS failure | each, cap −20 | −10 |
| TCP failure | each, cap −20 | −10 |
| Log errors | ≥ 1 / ≥ 5 / ≥ 20 error lines | −3 / −8 / −15 |

| Score | Grade |
|---|---|
| 90–100 | Healthy |
| 75–89 | Good – keep an eye on it |
| 50–74 | Degraded – action recommended |
| 0–49 | Critical – act now |

Thresholds live at the top of `endpoint_health/scoring.py` — tune them to your
environment rather than treating them as universal truth.

## Sample report

`--demo` uses fixed fictional data for `demo-endpoint-01`, so the output is
identical on every run (handy for screenshots and regression tests). The
generated files are committed under [`examples/`](examples/):
[`endpoint-health.json`](examples/endpoint-health.json) and
[`endpoint-health.html`](examples/endpoint-health.html).

The demo machine scores **52/100 – Degraded**, and the report says exactly why:

```text
demo-endpoint-01: health score 52/100 (Degraded - action recommended)
  - 5  Disk / is 78% full.
  - 5  Memory is 76% used.
  -15  Critical process 'endpoint-agent' is down.
  - 5  Service 'cups' is down.
  -10  TCP check failed for intranet.example.invalid:8443.
  - 8  Log contains 7 error line(s).
```

That reads like a triage note: restart/repair the endpoint agent, check why
the intranet service on 8443 is unreachable, then look at disk and memory
before they become the next ticket. The HTML report shows the same deductions
plus per-check tables (disk, CPU/memory, processes/services, network timings,
and the latest log error lines from
[`sample_data/sample.log`](sample_data/sample.log), whose error/warning counts
match the demo snapshot — a test keeps them in sync).

## Tests

```bash
python3 -m unittest        # 36 tests, no network access needed
```

Network checks are tested with mocked resolvers/connectors (success, DNS
failure, TCP timeout, connection refused), scoring bands and caps are tested
at their boundaries, the HTML report is tested for escaping untrusted values,
and the CLI is tested end-to-end in demo mode and with a Windows-style
snapshot import.

## Project structure

```text
endpoint-health-monitoring/
├── endpoint_health/
│   ├── collector.py   # disk, CPU/memory, processes/services, DNS/TCP, log scan, demo data
│   ├── scoring.py     # 0–100 score, explained deductions, caps, grades
│   ├── report.py      # JSON + self-contained HTML report generation
│   └── cli.py         # argparse CLI, config loading, --fail-under exit code
├── scripts/
│   └── Get-EndpointHealth.ps1   # Windows collector (services, disk, event log → JSON)
├── sample_data/sample.log       # fictional log matching the demo snapshot
├── examples/                    # generated demo report (JSON + HTML)
├── tests/                       # unittest suite (mocked network)
└── config.example.json
```

## Limitations

- **Point-in-time, single endpoint.** No agent, scheduling, history,
  trending, alerting, or central dashboard. It answers "how is this machine
  right now?" — pair it with cron/Task Scheduler and `--fail-under` for
  repeated checks.
- **CPU/memory are Linux-first in Python** (`/proc`); elsewhere they report
  `unknown` rather than guessing. On Windows, the PowerShell collector fills
  that gap (its CPU figure is a point-in-time `LoadPercentage`, a rough
  signal, not a sampled average).
- **Service checks are systemd-only** in Python; Windows services go through
  the PowerShell script. Process names are matched exactly (Linux `comm`
  names are also truncated to 15 characters by the kernel).
- **The log scan is a keyword count**, not a parser. It will miss errors that
  don't say ERROR/CRITICAL and count lines that merely mention them. Good
  enough for triage, not for forensics.
- **Thresholds are opinionated defaults.** A build server at 85% disk and a
  reception PC at 85% disk are different problems; tune `scoring.py`.
- **Not a security tool.** It does not check patching, antivirus definitions,
  firewall state, or encryption, and a high score does not mean "secure".

## Lessons learned

- **"Unknown" is a result, not a failure.** The easiest bug in health
  tooling is reporting green for checks that never ran. Every collector here
  returns an explicit `unknown` status, the report lists them separately, and
  scoring ignores them — so a missing `systemctl` can't masquerade as healthy
  services.
- **Caps matter as much as weights.** Without per-category caps, five dead
  services (often one root cause) would zero the score and hide everything
  else. DNS and TCP are capped separately for the same reason: one outage
  shouldn't be billed twice.
- **Design for mocking from the start.** Passing the resolver/connector/
  process-lister in as parameters cost almost nothing and made the whole
  network layer testable offline, including timeouts that would otherwise
  need a deliberately broken network.
- **A snapshot contract beats a monolith.** Keeping collection, scoring, and
  reporting separate — joined by one plain dict/JSON shape — is what let the
  PowerShell collector and demo mode reuse the same scoring and reports for
  free.
- **Explain the number or don't show it.** A bare "52" invites arguments; a
  list of deductions with reasons turns the report into a work list.

## Possible next steps

- History file (append each run's score) + a tiny trend sparkline in the HTML.
- Patch/antivirus/firewall checks on Windows via the PowerShell collector.
- Configurable thresholds in the JSON config instead of code constants.
- Optional webhook/email alert when `--fail-under` trips.

## License

MIT — see [LICENSE](LICENSE).
