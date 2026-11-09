# Safety and authorization

## Read-only

`status`, `recent`, `read-visible`, and `contacts` may restore or navigate the WeChat window but do not send or edit data. Scope chat reading to the user-requested people, groups, and time intent.

## External writes

Sending messages, changing remarks, managing groups, and materializing UIA change external state. Perform them only when the user explicitly requests the action. Verify the exact target before the mutation.

## Sending

- Require an exact contact or group name and final message text.
- Stop if the search result is missing or ambiguous.
- Do not retry when the send result is uncertain; mark it for manual review.
- Use unique task IDs in automated delivery systems to prevent duplicate messages.

## Remarks

- Dry-run first.
- Change one contact at a time.
- Read the profile back and compare the exact value.
- Preserve the original remark in a local log for recovery.

## UIA materialization

Materialization writes one verified byte in the running WeChat process. It does not patch files on disk, but it is still a live process mutation. Obtain explicit authorization and verify the WeChat version, module address, current byte, and resulting root class.

