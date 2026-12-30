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
  despite deny-delete sharing. We separately test a junction conversion
  between validation and a relative create. A refused operation is an
  acceptable outcome of the adversarial experiment; escaping the fixture
  is not.
- Accepts only literal, ASCII slash-separated relative names, rejects
  ambiguous/reserved names and nonregular or hard-linked files, and confines
  fixture writes to the existing TotalMarker output-prefix convention. This
  is deliberately more restrictive than the eventual pathname contract.
- Stages a new file under a unique name, writes and flushes through that
  handle, then renames that same opened object in its parent directory
  without replacing anything. On failure it disposes only its own opened
  staging object.
- Uses an exclusive open for the fixture lock and leaves its name in place.
  Two processes must not acquire it at the same time; killing the owner must
  release the handle without requiring a manual lock-file deletion.

The extended native rename probe deliberately tries replacement while an
existing target is open. If the operation refuses, guarded replacement is
not established. If it succeeds, the same flag can bypass a retained
target guard; it is not proof of compare-and-swap. Neither result qualifies
existing-file replacement for production. The probe prints the outcome and
checks the original open handle, final target bytes, and outside sentinel.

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
alias or changing system settings.

The experiment still needs independent review and both native results.
Do not enable Windows writes on the strength of the lexical tests or a
green fixture run alone. This is not yet a production implementation:
existing-file replacement, handle-relative append/removal, private-root
ACL and owner checks, supported Unicode/long paths, archive namespace
validation, internal symlink semantics, and durability after power loss
remain outside this trial. It does not defend against an administrator
altering the filesystem, or establish that arbitrary same-account hostile
processes cannot modify project files. There is no fallback to pathname
writes when a native operation is unavailable.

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
