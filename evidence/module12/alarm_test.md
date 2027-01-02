# Forced test alarm (2027-01-02 04:05 UTC)

`aws cloudwatch set-alarm-state` on `claimsense-5xx`, reason "forced test alarm, not a real incident". Not a real error.

| time (UTC) | alarm history |
|---|---|
| 04:05:58 | OK -> ALARM; notification action to the `claimsense-alarms` SNS topic succeeded |
| 04:07:08 | ALARM -> OK at the next evaluation; notification action succeeded |

The email subscription shows as confirmed. This shows AWS sent the notifications; that the mail arrived in the inbox
is for the recipient to confirm.
