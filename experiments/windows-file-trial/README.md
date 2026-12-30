# Experimental Windows file safety

This is a feasibility experiment, not a supported filesystem backend. It is
not imported by the launcher or TotalMarker, installed, or included in a
portable package. It changes no desktop behavior. The tests create and
remove disposable fixtures on a local NTFS volume only.

## Contract being explored

The Unix `RootFS` retains directory descriptors and opens final components
without following links. A Windows replacement must not move this safety
boundary to a preflight pathname check.

The trial:

- Uses one component at a time relative to native retained directory
  handles, including the ancestors of the fixture root. It opens reparse
  objects without following them, checks exact canonical spelling, disk
  type, volume, and attributes, and rejects case-sensitive directories.
- Retains the ancestor handles without delete sharing. A relative open is
  still required: metadata-only access can modify reparse information
  despite deny-delete sharing. The test converts an empty held directory
  to a real junction inside `publish_new`, immediately before its staging
  open. It observes the outside directory before staging cleanup, and logs
  whether the native relative create was refused or opened in the retained
  directory. A separate injected ancestor-check refusal after a real stage
  write verifies that the pre-rename recheck is called and prevents
  publication; a real junction conversion of that now-populated directory
  is not assumed to be possible.
- Accepts only literal, ASCII slash-separated relative names, rejects
  ambiguous/reserved names and nonregular or hard-linked files, and confines
  fixture writes to the existing TotalMarker output-prefix convention. This
  is deliberately more restrictive than the eventual pathname contract.
  The native short-name test bypasses lexical filtering and checks that
  the actual short alias resolves to its canonical long name, which
  `verified_open` then refuses.
- Stages a new file under a unique name, writes and flushes through that
  handle, then renames that same opened object in its parent directory
  without replacing anything. On failure it disposes only its own opened
  staging object.
- Uses an exclusive open for the fixture lock and leaves its name in place.
  Two processes must not acquire it at the same time; killing the owner must
  release the handle without requiring a manual lock-file deletion.

The link tests distinguish a native reparse refusal from rejecting the
attributes of an opened reparse object. The layers intentionally overlap:
these tests do not establish that each flag is individually necessary.
An existing final destination is instead protected by no-replace rename;
the collision tests must reach that actual native rename and preserve the
original file or link.

The extended native rename probe runs the same operation without a reader,
with a reader sharing delete access, and with a reader denying delete
access. It records inconclusive controls as such, checks any original open
handle, final target bytes, and the outside sentinel. If replacing a target
with a deny-delete reader succeeds, the same flag can bypass a retained
target guard. If it refuses, the reader may be preventing replacement.
Neither result qualifies existing-file replacement or compare-and-swap for
production.

## Run

```powershell
python -B experiments/windows-file-trial/test_trial.py
```

The narrow CI workflow selects Windows x64 and ARM64, selects a native
Python interpreter, and checks its architecture explicitly. It does not
claim a successful Windows qualification on Linux, under an emulator, or
if the native symlink fixture cannot be made. A native short-name check
may be skipped if the fixture volume has 8.3-name creation disabled; that
limitation remains in the test result rather than creating a synthetic
alias or changing system settings. A case-sensitive-directory test also
creates a disposable case-sensitive subdirectory when the runner allows
it; a refused fixture setup is reported as unqualified, not a passed
refusal test.

The original 16-test fixture passed on both native hosted architectures:
x64 was Windows Server 2025 (build 26100), and ARM64 was Windows 11
Enterprise (build 26200), both using native Python 3.13.17. Junction
conversion while a directory handle was retained succeeded on both;
the original deny-delete replacement probe refused on both. These are
baseline observations, not results for the expanded tests in this version.

GitHub's hosted Windows runners run as administrators with UAC disabled
([runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)).
An ordinary-user run on each architecture and native Windows 11 x64
remain untested. So do Windows 10, other Python versions, filter drivers
such as antivirus or sync software, and negative fixtures for non-NTFS,
non-fixed drives, or different-volume traversal. The existing volume and
drive checks are exercised only on a fixed local same-volume NTFS fixture.

Do not enable Windows writes on the strength of the lexical tests or a
green hosted fixture run alone. This is not yet a production implementation:
existing-file replacement, handle-relative append/removal, private-root
ACL and owner checks, supported Unicode/long paths, archive namespace
validation, internal symlink semantics, interrupted staging cleanup, the
post-rename error contract, and durability after power loss remain outside
this trial. It does not defend against an administrator altering the
filesystem, or establish that arbitrary same-account hostile processes
cannot modify project files. There is no fallback to pathname writes when
a native operation is unavailable.

## Native API references

- [NtCreateFile](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile)
- [OBJECT_ATTRIBUTES](https://learn.microsoft.com/en-us/windows/win32/api/ntdef/ns-ntdef-_object_attributes)
- [NtQueryInformationFile](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntqueryinformationfile)
- [NtSetInformationFile](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntsetinformationfile)
- [FILE_RENAME_INFORMATION](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information)
- [GetFinalPathNameByHandleW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew)
- [Naming files and paths](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)

The native relative-open flags are a feasibility question, not an assumed
promise across Windows versions/filter drivers. Unsupported calls refuse.
