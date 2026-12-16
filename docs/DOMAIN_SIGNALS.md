# Offline domain and role signals

The CLI, Python job worker, and single-address inspection share these rules.
Bulk CSV and JSONL and the API expose `domain_category`, `did_you_mean`,
`domain_dataset_version`, role type, and campaign reason codes. The
dashboard's row details display these fields when present.

| Signal | Application policy |
| --- | --- |
| Disposable or burner provider domain | Reject for the campaign before DNS or mailbox verification. |
| Documented forwarding or privacy relay domain | Review before DNS or mailbox verification. |
| System role, such as abuse or postmaster | Reject under both built-in profiles. |
| Executive, department or generic role | Apply the selected campaign profile and fit threshold. |
| Known typo mapping | Review and return a suggested address with the original local part and plus tag. Preserve the input. |

Role labels describe the alias pattern. Domain classifications are based on
known domains and domain boundaries. Private and self-hosted forwarding
arrangements can be invisible to this method.

## Sources and updates

The repository packages a pinned CC0 disposable domain snapshot, its source
revision, and its upstream license. Relay rules cover documented Apple,
Mozilla, and SimpleLogin domains. Use a reviewed upstream revision to obtain
the disposable list and LICENSE.txt from the same commit, replace the
bundled data and revision, then run pytest and build the wheel. The verifier
reads the bundled snapshot locally and never fetches lists during a job.

- [Disposable domain source and licensing](https://github.com/disposable-email-domains/disposable-email-domains)
- [Apple relay domains](https://support.apple.com/en-us/105078)
- [Mozilla relay domains](https://support.mozilla.org/en-US/kb/general-questions-about-relay-email-domains)
- [SimpleLogin hosted aliases](https://simplelogin.io/docs/getting-started/restore-alias/)

For a reviewed exact-domain override, create a local JSON file and set
`OIKKO_DOMAIN_OVERRIDES` to its absolute path in the API and worker
environment. Reload the processes and keep the same file in both. Increment
its version on each change. Allowed values are `DISPOSABLE`, `PRIVACY_RELAY`,
`FREE_PROVIDER`, and `UNLISTED`. For example:

```json
{
  "version": "operator-review-1",
  "domains": {
    "forwarder.example.org": "PRIVACY_RELAY",
    "reviewed.example.org": "UNLISTED"
  }
}
```
