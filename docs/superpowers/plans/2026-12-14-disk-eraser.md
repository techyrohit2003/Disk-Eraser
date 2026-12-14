# Disk Eraser Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A page on this Mac that erases a connected external SSD or hard disk completely with one button and one confirm.

**Architecture:** A small local web server (Python standard library) reads the Mac's disk list and offers only external physical disks. For an erase the Mac itself opens the chosen disk and hands it over (`/usr/libexec/authopen`, one Touch ID or password); the tool then writes over every byte and reads every byte back by itself, and uses `diskutil` only for the short steps (unmount, mount again, make an empty drive, eject), each with a time limit. One job at a time; the same-disk check runs before every try of every command. (Changed on 14 Dec 2026: the first version let `diskutil` do the long passes, and the Mac stopped its disk service in the middle of one; see the spec, "Why the tool writes by itself". Task 2 below was rewritten then. What the final review added afterwards, such as the check before every try and mounting again, is in the spec and the code, not in the task texts.)

**Tech Stack:** Python 3.9 standard library (`/usr/bin/python3`), `diskutil`, `ioreg`, `caffeinate`, `hdiutil` (tests only), one HTML file with plain JavaScript, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-14-disk-eraser-design.md`

## Global Constraints

- Standard library only. Run everything with `/usr/bin/python3`.
- The server listens on `127.0.0.1:8642` and nowhere else.
- Only `eraser/job.py` may run a `diskutil` verb that changes a disk (`unmountDisk`, `mountDisk`, `eraseDisk`, `eject`) and only it may open a disk for writing. `eraser/engine.py` writes only to the handle it is given. `eraser/macdisks.py` runs read-only commands only.
- A disk name must match `^disk[0-9]+$` before it is put in a command.
- Unknown or missing facts about a disk mean "not offered".
- Page copy is English and exactly as the spec gives it. No product or model names of ours on the page. Light page only; system font; nothing sticky.
- Tests run with `/usr/bin/python3 -m unittest discover -s tests -v` from the project folder.
- Tests that run real erase commands may target only a disk image they created themselves.

## Review Focus

1. A disk unplugged in the middle of a pass: the job ends as failed with the "may be partly overwritten" sentence, and no later command runs. (Task 2)
2. Two external disks connected: every command of a job names the chosen disk only. (Task 2, Task 3)
3. A drive name holding HTML (`<img src=x onerror=...>`): the page shows it as text. (Task 4)
4. The page closed during a long job: the idle stop must not end the server while a job runs. (Task 3)
5. One disk whose `diskutil info` fails or lacks a key: that disk is not offered and the other disks still are. (Task 1)

---

### Task 1: Reading the disks (`eraser/macdisks.py`)

**Files:**
- Create: `eraser/__init__.py`, `eraser/macdisks.py`
- Test: `tests/__init__.py`, `tests/fixtures.py`, `tests/test_macdisks.py`

**Interfaces:**
- Produces:
  - `Disk` — frozen dataclass: `bsd: str`, `reg_id: int`, `size: int`, `name: str`, `medium: str` (`"ssd"`, `"hdd"` or `"unknown"`), `volumes: tuple` of `(name: str, size: int)`.
  - `run_plist(argv: list) -> object` — runs a command, returns its parsed property list; empty output gives `[]`; a failing command raises `DiskReadError`.
  - `list_disks(run=run_plist) -> list` of `Disk` — the disks that may be offered, in disk-name order.
  - `find_disk(bsd: str, run=run_plist) -> Optional[Disk]` — the same checks for one disk; `None` when it may not be offered now.
  - `counters(bsd: str, run=run_plist) -> Optional[tuple]` — `(bytes_written, write_errors)` from the I/O registry, `None` when not found.
  - `offer_refusal(bsd, info, reg, listed, system_disks) -> Optional[str]` — `None` when the disk may be offered, else the reason. Pure; used by the tests.
- Commands it may run: `diskutil list -plist external physical`, `diskutil list -plist`, `diskutil info -plist <disk-or-path>`, `ioreg -a -r -c IOBlockStorageDevice -l`.

`tests/fixtures.py` holds the recorded answers as Python dicts: this Mac's own disk (`disk0`, with the root volume's `APFSPhysicalStores` = `disk0s2`), the USB SSD (`disk4`, 500107862016 bytes, registry id 4295956384, medium `Solid State`, vendor `Cablet`, product `USB 3.1`, location `External`), and builders for a hard disk (`Rotational`), a disk image (`VirtualOrPhysical` = `Virtual`) and an external startup disk. `fake_run(answers)` returns a `run` that looks the command up in a dict and raises `DiskReadError` for a missing one.

- [ ] **Step 1: Write the failing tests** in `tests/test_macdisks.py`:

```python
def test_usb_ssd_is_offered(self):
    disks = macdisks.list_disks(run=fixtures.fake_run(fixtures.mac_with_usb_ssd()))
    self.assertEqual([d.bsd for d in disks], ["disk4"])
    d = disks[0]
    self.assertEqual((d.reg_id, d.size, d.name, d.medium),
                     (4295956384, 500107862016, "Cablet USB 3.1", "ssd"))

def test_rotational_is_hdd_and_unreported_is_unknown(self): ...   # "hdd", "unknown"
def test_volumes_listed_by_name_and_size(self): ...                # ("NO NAME", 104857600) and content name when a drive has no name
def test_refused(self):
    # each line changes ONE fact of the offered USB SSD and expects a refusal
    for change in ({"Internal": True}, {"OSInternalMedia": True}, {"WholeDisk": False},
                   {"VirtualOrPhysical": "Virtual"}, {"SystemImage": True},
                   {"WritableMedia": False}, {"Internal": None}, {"VirtualOrPhysical": None}):
        ...assertIsNotNone(macdisks.offer_refusal(...))
def test_refused_when_registry_says_internal_or_is_missing(self): ...
def test_refused_when_not_in_external_physical_list(self): ...
def test_refused_when_it_holds_the_running_system(self): ...       # external startup disk
def test_refused_when_sizes_disagree_or_zero(self): ...
def test_mac_own_disk_never_listed(self): ...                      # list_disks on the recorded Mac without USB -> []
def test_one_bad_disk_does_not_hide_the_others(self): ...          # info for disk5 raises; disk4 still listed
def test_find_disk_rejects_bad_names(self):                        # "disk4s1", "../disk4", "disk4; rm" -> None, run never called
def test_counters(self): ...                                       # (372592672768, 0) from the recorded registry
def test_empty_ioreg_output_means_no_disks(self): ...
```

- [ ] **Step 2: Run** `/usr/bin/python3 -m unittest tests.test_macdisks -v` — expect import errors.
- [ ] **Step 3: Implement `eraser/macdisks.py`.** Registry walk: for each root of the `ioreg` answer keep its `Device Characteristics` and `Protocol Characteristics`; walk down remembering the nearest ancestor that has `Statistics`; a node with `BSD Name`, `Whole` true gives that disk's registry id (`IORegistryEntryID`), size and counters. System disks: for `/` and `/System/Volumes/Data` take `ParentWholeDisk` and every `APFSPhysicalStores[].APFSPhysicalStore`, cut to `^disk[0-9]+`. Name: vendor + product from the registry, else `MediaName`, else `"External disk"`. Volumes: the disk's `Partitions` from `diskutil list -plist` (name = `VolumeName` or `Content` with `_` as spaces), plus `APFSVolumes` of any container whose physical store is on this disk.
- [ ] **Step 4: Run the tests** — expect all pass.
- [ ] **Step 5: Check against the real Mac (read-only):** `/usr/bin/python3 -c "from eraser import macdisks; print(macdisks.list_disks())"` — expect only the USB SSD while it is connected, never `disk0` to `disk3`.
- [ ] **Step 6: Commit.**

### Task 2: The write engine and the erase job (`eraser/engine.py`, `eraser/job.py`)

Rewritten on 14 Dec 2026 after the first real erase (spec: "Why the tool writes by itself"). The first version ran `diskutil randomDisk` and `zeroDisk`; that cannot be relied on.

**Files:**
- Create: `eraser/engine.py`, `eraser/job.py`
- Test: `tests/test_engine.py`, `tests/test_job.py`; helper `tests/fakedisk.py`
- Remove: `macdisks.counters` and its tests (nothing reads the Mac's write counter any more).

**Interfaces:**
- Consumes: `macdisks.Disk`, `macdisks.find_disk`.
- Produces (`engine`):
  - `CHUNK = 8 * 1024 * 1024`; exceptions `Stopped`, `Refused`, `NotBlank` (with `.offset`).
  - `Handle(fd)`: `size() -> int`, `pread(n, offset) -> bytes`, `pwrite(data, offset) -> int`, `flush()`, `close()`, `is_device(path) -> bool`.
  - `write_pass(handle, size, kind, *, progress, should_stop, chunk=CHUNK)`; `kind` is `"random"` or `"zeros"`; covers bytes `0..size`; ends with `handle.flush()`; `progress(bytes_done)` after each chunk.
  - `check_blank(handle, size, *, progress, should_stop, chunk=CHUNK)`; raises `NotBlank` at the first byte that is not zero.
  - `open_with_permission(path, *, authopen="/usr/libexec/authopen", should_stop=None) -> Handle`; runs `authopen -stdoutpipe -o 2 <path>` and takes the open disk it sends back; `Refused` when none comes.
- Produces (`job`):
  - `Job(disk, *, find=macdisks.find_disk, open_device=engine.open_with_permission, run_command=run_command, keep_awake=keep_awake, log=None, clock=time.monotonic)`
  - `Job.start() -> None` (worker thread), `Job.join(timeout=None)`, `Job.stop() -> None`, `Job.snapshot() -> dict`.
  - `run_command(argv, timeout) -> (exit code, or None when it timed out; last output line)`. `keep_awake() -> process` starts `caffeinate -i -m -s`.
  - `snapshot()` keys: `state` (`"running"`, `"done"`, `"failed"`, `"stopped"`), `disk` (`name`, `size`, `bsd`), `step`, `steps`, `label`, `percent` (float or `None`), `seconds_left` (int or `None`), `message`.

Order of a job: same-disk check; `diskutil unmountDisk <bsd>`; same-disk check; `open_device("/dev/r<bsd>")`; the open disk must be that device, must report `disk.size`, and the same-disk check must pass once more; random pass (not for `hdd`); zero pass; check; close; same-disk check; `diskutil eraseDisk ExFAT ERASED GPT <bsd>`; same-disk check; `diskutil eject <bsd>`. `eraseDisk` and `eject` get a second try when the first fails or times out; `unmountDisk` only when it times out.

Page steps: `"Writing random data"`, `"Writing zeros"`, `"Checking it is blank"`, `"Making empty drive"` (hard disk: the last three). With `step` 0: `"Starting"` (unmount), `"Waiting for Touch ID or password"`, and at the end `"Finishing"` (eject).

Messages (exact):
- done: `Erased. You can unplug it.`
- format failed: `Erased. The empty drive could not be made; format the disk before using it.`
- eject failed: `Erased. Eject the disk in Finder before unplugging it.`
- unmount failed: `The disk is in use. Close its windows and files, then press Delete again. Nothing was erased.`
- same-disk check failed before the first write: `The disk changed or was unplugged. Nothing was erased.`
- permission not given: `The Mac did not give permission. Nothing was erased.`
- a pass or the check could not be finished: `Failed while <label in lower case>. The disk may be partly overwritten and needs a full erase.`
- the check found a byte that is not zero: `The check found data left on the disk. The disk may be faulty. Erase it again.`
- stopped: `Stopped. The disk is partly overwritten and needs a full erase.`; before the first write: `Stopped. Nothing was erased.`; during the check: `Stopped during the check. The disk was overwritten but not checked. Format it before using it.`

- [ ] **Step 1: Write the failing engine tests** in `tests/test_engine.py`, on plain files:

```python
def test_zero_pass_overwrites_every_byte(self): ...          # file of 0xAB, size not a multiple of the chunk
def test_random_pass_overwrites_every_byte(self): ...        # no chunk-sized run of the old byte left; two runs differ
def test_pass_reports_progress_up_to_the_size(self): ...
def test_pass_never_writes_past_the_size(self): ...          # file longer than size keeps its tail
def test_stop_ends_a_pass_early(self): ...                   # Stopped raised; bytes after the stop point untouched
def test_a_failed_write_is_raised(self): ...                 # fake handle: OSError at an offset
def test_a_short_write_is_finished(self): ...                # fake handle writing half of what it is given
def test_check_passes_on_zeros(self): ...
def test_check_finds_one_wrong_byte_anywhere(self): ...      # first byte, a chunk border, the last byte -> NotBlank.offset
def test_check_fails_on_a_short_read(self): ...
def test_handle_size_of_a_file(self): ...
def test_open_with_permission_takes_the_handle_sent_back(self): ...   # pretend authopen that sends an open file
def test_open_with_permission_refused(self): ...             # pretend authopen that exits 1 and sends nothing
def test_open_with_permission_stopped_while_waiting(self): ...
```

- [ ] **Step 2: Run** `/usr/bin/python3 -m unittest tests.test_engine -v` — expect failures. **Implement `eraser/engine.py`.** Run again — expect all pass.
- [ ] **Step 3: Write the failing job tests** in `tests/test_job.py`. The disk is a `tests/fakedisk.py` handle over a temp file that starts full of old data; the command runner is a fake that records each `argv`:

```python
def test_ssd_erase_leaves_only_zeros(self): ...               # steps seen: random, zeros, check, empty drive; commands in order; "Erased. You can unplug it."
def test_unknown_medium_gets_two_passes(self): ...
def test_hard_disk_gets_no_random_pass(self): ...
def test_same_disk_check_before_every_command_and_after_the_open(self): ...
def test_changed_id_stops_before_any_command(self): ...       # nothing run, nothing opened, file untouched
def test_changed_size_or_missing_disk_stops(self): ...
def test_disk_swapped_between_unmount_and_open(self): ...     # the opened handle is closed unwritten
def test_open_disk_of_another_size_is_refused(self): ...
def test_open_disk_that_is_not_that_device_is_refused(self): ...
def test_permission_not_given(self): ...
def test_disk_unplugged_mid_pass(self): ...                   # handle raises OSError; failed; no later command; handle closed
def test_unmount_failure_erases_nothing(self): ...
def test_disk_that_does_not_keep_writes_fails_the_check(self): ...
def test_format_failure_still_erased(self): ...               # state "done", format-failed message, eject still attempted
def test_format_is_tried_twice(self): ...
def test_eject_failure_still_erased(self): ...
def test_disk_changed_after_the_check_makes_no_drive(self): ...
def test_stop_during_a_pass(self): ...
def test_stop_while_waiting_for_permission(self): ...
def test_stop_during_the_check(self): ...
def test_progress_and_time_left(self): ...                    # half written -> 50.0; seconds_left from the fake clock
def test_every_command_names_only_the_chosen_disk(self): ...
def test_bad_disk_name_refused(self): ...                     # Disk(bsd="disk4s1") -> ValueError
def test_keep_awake_started_and_ended(self): ...              # also ended after a failure
def test_handle_closed_before_the_format(self): ...
```

- [ ] **Step 4: Run** `/usr/bin/python3 -m unittest tests.test_job -v` — expect failures. **Implement `eraser/job.py`.** Speed for the time left: the progress samples of the last 30 s. `log` gets one line per event (job start, each step with its result, the final message).
- [ ] **Step 5: Run the whole suite** — expect all pass. **Commit.**

### Task 3: The local server (`eraser/server.py`)

**Files:**
- Create: `eraser/server.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `macdisks.list_disks`, `job.Job`.
- Produces:
  - `PORT = 8642`, `IDLE_SECONDS = 600`.
  - `App(*, list_disks=macdisks.list_disks, make_job=Job, clock=time.monotonic, token=None)` with `state() -> dict`, `erase(reg_id: int, size: int) -> (status: int, body: dict)`, `stop() -> (status, body)`, `idle() -> bool`.
  - `make_server(app, port=PORT) -> ThreadingHTTPServer` bound to `127.0.0.1`.
  - `main()` — also writes job log lines to `var/disk-eraser.log`.
- HTTP: `GET /` (the page, `{{TOKEN}}` replaced), `GET /api/state`, `POST /api/erase` body `{"id": int, "size": int}`, `POST /api/stop`. Token in the `X-Token` header.
- `state()` body: `{"disks": [{"id", "size", "name", "kind", "volumes": [{"name", "size"}]}], "job": snapshot-or-null}`; `kind` is `"SSD"`, `"Hard disk"` or `""`.
- Every answer carries `Cache-Control: no-store`, `X-Frame-Options: DENY` and `Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'`.

- [ ] **Step 1: Write the failing tests** in `tests/test_server.py` (a real server on port 0 with fake `list_disks` and a fake job class):

```python
def test_state_lists_disks_and_no_job(self): ...
def test_page_carries_the_token_and_headers(self): ...
def test_wrong_host_is_refused(self): ...                 # Host: evil.example -> 403, also for GET /
def test_erase_needs_the_token(self): ...                 # none or wrong -> 403, no job made
def test_erase_with_foreign_origin_is_refused(self): ...  # Origin: http://evil.example -> 403
def test_erase_starts_a_job_for_the_matching_disk(self): ...   # two disks listed; job made with the one whose id and size match
def test_stale_id_or_wrong_size_is_refused(self): ...     # 409 "That disk is no longer connected."
def test_second_erase_while_running_is_refused(self): ... # 409 "An erase is already running."
def test_stop_without_a_running_job(self): ...            # 409
def test_stop_calls_job_stop(self): ...
def test_bad_json_is_400_and_unknown_path_404(self): ...
def test_idle_only_after_600s_without_requests_and_no_running_job(self): ...   # fake clock
def test_finished_job_stays_in_state_until_next_erase(self): ...
```

- [ ] **Step 2: Run** `/usr/bin/python3 -m unittest tests.test_server -v` — expect failures.
- [ ] **Step 3: Implement `eraser/server.py`.** Host must be `127.0.0.1:<port>` or `localhost:<port>`; token compared with `hmac.compare_digest`; `Origin`, when sent, must be `http://127.0.0.1:<port>` or `http://localhost:<port>`. A watchdog thread calls `server.shutdown()` when `app.idle()`.
- [ ] **Step 4: Run the tests** — expect all pass.
- [ ] **Step 5: Commit.**

### Task 4: The page (`eraser/page.html`)

**Files:**
- Create: `eraser/page.html`
- Test: `tests/test_page.py`

**Interfaces:**
- Consumes: the HTTP answers of Task 3.

Copy (exact): title `Disk Eraser`; no disk: `Connect an external disk.`; button `Delete all data`; confirm `Erase <name> (<size>)? Everything on it will be gone for good.` with `Erase forever` and `Cancel`; running `Step <n> of <m> · <label>`, `<p>%`, `about <t> left`, `Keep the disk connected and the lid open`, `Stop`; results as the job's `message`. Sizes as macOS shows them: decimal, `500 GB`, `104.9 MB`, `1 TB`.

- [ ] **Step 1: Write the failing tests** in `tests/test_page.py`: the file has `{{TOKEN}}` exactly once; contains each fixed string above; does not contain `innerHTML`, `document.write`, `eval(` or `http://` / `https://` (nothing loaded from outside); has no `prefers-color-scheme`.
- [ ] **Step 2: Run** — expect failures.
- [ ] **Step 3: Write `eraser/page.html`.** One file; `fetch('/api/state')` every second; all text set with `textContent`; the confirm is a `<dialog>`; white page, system font, grey 1px borders, one red button.
- [ ] **Step 4: Run the tests** — expect pass.
- [ ] **Step 5: Look at it.** Start the server with a fake `list_disks` (one SSD named `<img src=x onerror=alert(1)>`, one hard disk) and a fake running job; take headless Chrome pictures at 1280 px of: no disk, two disks, confirm open, running at 42%, done, failed. The odd name must show as text.
- [ ] **Step 6: Commit.**

### Task 5: Real commands on a disk image (`tests/test_image_e2e.py`)

**Files:**
- Create: `tests/test_image_e2e.py`

**Interfaces:**
- Consumes: `job.Job`, `macdisks`.

Each test makes its own image with `hdiutil create`, attaches it, and before any job asserts that `diskutil info -plist <bsd>` says `VirtualOrPhysical` = `Virtual` and that `hdiutil info -plist` maps that disk to the image file it just made. The job gets a test `find` that returns the image's `Disk` while its registry id and size are unchanged, and a test `open_device` that opens the image's own device (it belongs to the user who attached it), where the tool would ask the Mac.

- [ ] **Step 1: Write the tests:**

```python
def test_ssd_path_removes_the_marker_and_leaves_ERASED(self): ...
    # 64 MB exFAT image, a 1 MB file of a random marker; job medium "ssd";
    # after: state "done"; image detached; marker not in the image file's bytes;
    # re-attach: volume name "ERASED", file system exFAT
def test_hard_disk_path_removes_the_marker(self): ...           # medium "hdd"
def test_apfs_image_is_erased_too(self): ...                    # image made with -fs APFS, mounted
def test_disk_in_use_erases_nothing(self): ...                  # a file held open on the volume -> unmount message, marker still there
def test_stop_really_stops(self): ...                           # 1 GB image; stop during the random pass; state "stopped" within 15 s;
                                                                # the image's device can be opened again (the job closed it)
def test_registry_id_survives_the_passes(self): ...             # same id before unmount and after the check
```

- [ ] **Step 2: Run** `/usr/bin/python3 -m unittest tests.test_image_e2e -v` — fix `job.py` or `engine.py` where the real device or real `diskutil` behaves differently from the fakes (APFS unmount, device size, flush), adding a unit test in `tests/test_job.py` for each change.
- [ ] **Step 3: Run the whole suite** — expect all pass.
- [ ] **Step 4: Commit.**

### Task 6: Starting it, the Desktop icon, the real run

**Files:**
- Create: `start.sh`, `make-app.sh`, `README.md`

- [ ] **Step 1: Write `start.sh`:** if `http://127.0.0.1:8642/` does not answer, start `/usr/bin/python3 -m eraser.server` from the project folder in the background with output to `var/server.out`, wait up to 5 s for it to answer; then `open` the address.
- [ ] **Step 2: Write `make-app.sh`:** `osacompile` an applet `Disk Eraser.app` on the Desktop that runs `start.sh` and quits.
- [ ] **Step 3: Check:** run `start.sh` twice — one server process, page opens both times; `curl -H 'Host: evil.example' http://127.0.0.1:8642/` gives 403; `lsof -nP -iTCP:8642 -sTCP:LISTEN` shows `127.0.0.1` only.
- [ ] **Step 4: `README.md`:** ten lines — what it does, how to start it, what it never touches, the two honest limits from the spec.
- [ ] **Step 5: Commit.**
- [ ] **Step 6: Real run, only with the owner's yes:** erase the empty 500 GB SSD from the page; watch every step; afterwards the disk is ejected and on re-plug shows one empty drive named ERASED.
