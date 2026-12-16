# Security, privacy, and verification roadmap

Implement in the order below. The application reports the evidence available
for each gate. Local tests establish application behavior. Independent reports,
signed terms, and staging measurements establish separate release gates.

| Step | Work | Acceptance |
| --- | --- | --- |
| 1. Audit scope and evidence | Map components and owners. Add an operator-only evidence register with dated reviews and freshness checks. Specify independent audit and penetration-test procurement. | Tenant tokens cannot read operator evidence. Expired or missing evidence remains open. Independent auditor signs the scoped report and a tester supplies a dated summary and retest record. |
| 2. Privacy and residency | Map ingestion, storage, DNS, backups, restores, callbacks, exports, support and logs. Enforce a configured tenant-to-region map at admission. | Reject a tenant assigned to another region. On staging, verify actual locations and single-region failover and restores. Counsel reviews and signs required DPA, transfer terms, and BAA where applicable. |
| 3. Encryption and keys | Add an opt-in strict deployment policy for API HTTPS and verified PostgreSQL TLS. Document the encryption baseline and rotation/restore procedure. | Run negative HTTP, CA and hostname tests. Verify host-side AES-256 coverage for disks, snapshots, backups and export storage. Exercise key access, rotation, and restore on staging. |
| 4. Subprocessors and incident response | Add a reviewed vendor inventory, separately approved public register, and an operator drill clock. Document escalation and notification. | Confirm published records match approved fields. Record a timed exercise and signed commitments after counsel review. |
| 5. Reliability and security frontend | Add interactive inspection, live limits, and resumable browser bulk upload with a separate evidence view. Report callback state using tenant-scoped reads. | Connect the production React build to the Python API and verify the corresponding success, partial, and denied states using synthetic inputs. |
| 6. Campaign verification | Show the evidence chain and define the production list release criteria. Measure coverage, unknowns and bounce outcomes on approved data. | Demonstrate a controlled mailbox route, labeled cohorts, independent holdout results and a governed production export. Keep uncertain addresses in Review. |

## Independent evidence and operator decisions

- **#13.** Scope the API, worker, database, deployment, backups, releases,
  support access, and security operations. Assign control owners and record
  operating evidence. Obtain separate proposals from a qualified SOC 2 audit
  firm or an accredited ISO/IEC 27001 certification body and an independent
  penetration-testing firm. Verify scope, dates, and remediation coverage.
  [AICPA description criteria](https://www.aicpa-cima.com/resources/download/get-description-criteria-for-your-organizations-soc-2-r-report)
  [IAF CertSearch](https://support.iafcertsearch.org/verifiers)
- **#14.** Choose launch markets, hosting regions, and support-access
  boundaries. Obtain hosting terms, subprocessors, and a DPA from the host's
  legal or trust center. Have counsel determine transfer mechanisms and HIPAA
  applicability. Verify the regional placement of every interface handling data.
  [EU controller–processor clauses](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX%3A32021D0915)
  [HHS cloud guidance](https://www.hhs.gov/hipaa/for-professionals/special-topics/health-information-technology/cloud-computing/index.html)
- **#15.** Obtain the database CA and inspect live connection and key settings
  through the host console or CLI. Keep rotation reports, key policy reviews,
  and restore output in an access-controlled evidence store. The hosting
  provider is a deployment choice. AWS's PostgreSQL storage is one documented
  example of AES-256 envelope encryption. A self-managed deployment needs
  equivalent disk, snapshot, export, and backup evidence.
  [PostgreSQL TLS](https://www.postgresql.org/docs/16/libpq-ssl.html)
  [AWS RDS encryption](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Overview.Encryption.html)
- **#17.** Name an incident commander, deputy, privacy lead, and communications
  approver. Obtain vendor terms and escalation contacts. Agree contractual
  clocks with counsel. Track detection and legal awareness independently and
  do not substitute an internal drill target for a statutory obligation.
  [NIST incident response](https://csrc.nist.gov/pubs/sp/800/61/r3/final)
  [EDPB breach notification guidance](https://www.edpb.europa.eu/system/files/documents/2023-04/edpb_guidelines_202209_personal_data_breach_notification_v2.0_en.pdf)

## Scoring

Track application gates with automated evidence, and count checklist closure
only when all required technical and external evidence is accepted. Report the
numerator and denominator. Measure verified-list quality separately using a
labeled cohort, target coverage and live hard-bounce outcomes. Engineering
readiness points are independent of deliverability percentages.

## Operator setup and acceptance steps

1. **Scope.** Assign audit, privacy, infrastructure, and incident owners.
   Keep independent reports, signed agreements, penetration-test findings,
   and staging traces in the operator's access-controlled evidence store.
   Mount an operator-maintained JSON register as `OIKKO_SECURITY_REGISTER`.
   Enter artifact references, owners, review dates, and evidence expiration
   dates under `evidence`. Use `issued_on` for the independent assurance and
   test gates. The API reports review metadata. Independent assurance still
   comes from the auditor and tester.

   The accepted keys are `scope`, `operating_evidence`, `attestation`,
   `penetration_test`, `data_flows`, `dpa`, `residency`, `baa`, `transport_tls`,
   `at_rest`, `key_access`, `rotation_restore`, `inventory`, `signed_terms`,
   `incident_plan`, and `tabletop`. Begin with `{"evidence": {}}` and add a
   record with `artifact_reference`, `owner`, and ISO dates `reviewed_on`,
   `issued_on` and `expires_on` as applicable.
2. **Access.** Generate a strong random operator secret in the deployment
   secret store. Set `OIKKO_SECURITY_TOKEN_DIGESTS` to its lowercase SHA-256
   digest. Multiple comma-separated digests support a rotation overlap.
   Distribute the plaintext by a secure operator channel. Redeploy with the
   new digest, confirm both credentials during the overlap, remove the old
   digest, and check that it is rejected. Use a separate tenant job credential
   for the verification API.
3. **Region.** Provision an isolated PostgreSQL database, backup destination,
   DNS path, logging and support policy for each approved region. Set
   `OIKKO_DEPLOYMENT_REGION` and `OIKKO_TENANT_REGIONS` on every API, worker,
   and dispatcher in that region. The mapping is a JSON object from tenant ID
   to region label. Apply `uv run --locked python -m oikko_email.jobs.worker --migrate`
   before deploying. The migration pins that database to the declared region.
   Give the runtime database role read-only access to the pin and reserve DDL
   for the migration role. Confirm the wrong-region and unpinned configurations
   fail. Restore a backup in the same region and trace a synthetic job from
   intake through export and the approved callback. Verify physical locations
   through the hosting console or CLI and retain the proof.
4. **TLS.** Set `OIKKO_REQUIRE_HTTPS=true` and `OIKKO_REQUIRE_DB_TLS=true` in the
   deployment. Terminate HTTPS at a trusted ingress configured for TLS 1.2 and
   1.3 and prevent direct network access to the application port. Configure
   Uvicorn to trust forwarded headers solely from that ingress, which must
   overwrite the incoming scheme header. Supply a TCP hostname and trusted
   `sslrootcert` to libpq from deployment configuration. Require server-side
   PostgreSQL TLS as well, and test plaintext rejection, TLS versions, hostname
   mismatch, and an untrusted CA. Capture the negotiated protocol for both API
   and worker. [NIST TLS guidance](https://csrc.nist.gov/pubs/sp/800/52/r2/final)
5. **Encryption at rest.** Include PostgreSQL files and WAL, job temporary
   directories, report snapshots, export destinations, and all backup copies.
   Choose one deployment path. For self-hosting, configure encrypted volumes
   with dm-crypt/LUKS, encrypted backup repositories with restic, and a separate
   key service such as OpenBao where needed. For managed hosting, enable the
   documented AES-256 controls and confirm the backup and export settings
   separately. Inventory customer-downloaded copies as a distinct boundary.
   Restrict key administration and use to separate principals where supported.
   Rotate the keys, restore synthetic records under the new configuration, and
   retain timings and permission-denial evidence.
   [Linux dm-crypt](https://docs.kernel.org/admin-guide/device-mapper/dm-crypt.html)
   [restic encryption](https://restic.readthedocs.io/en/v0.17.3/design.html)
   [OpenBao Transit key management](https://openbao.org/docs/secrets/transit/)
6. **Vendor publication.** Record each vendor's purpose, data categories,
   processing regions, HTTPS terms link, and review date in `vendors`. Set
   `approved_for_publication` only after review, then set `published_on`. The
   public endpoint returns records approved and reviewed by that date. List
   counsel's BAA determination under `baa_applicability` and reference the
   signed terms or determination. A register entry is evidence metadata.
7. **Incident rehearsal.** Configure `incident` with `owner_role`,
   `contact_reference`, and `exercise_target_minutes`. A contractual window
   needs `agreement_reference`. Exercise detection, triage, containment,
   awareness recording, internal escalation, notice decision, and recovery.
   Use **Security & privacy → Incident exercise** to measure timing. Have the
   privacy lead record when the contractual or legal clock started. Retain
   the timeline, deviations, decisions and follow-up owners. Publish the
   agreed subprocessor list and incident contact through the approved channel.

## Verified-list release steps

1. Import the `Official Business Email` column and apply current suppression.
   Keep the source-row number. Deduplicate candidates internally.
2. Resolve MX and address fallback on an approved resolver with measured
   capacity. Track NXDOMAIN, Null MX, transient DNS, and budget exhaustion
   separately. Mail routing identifies the domain path. Mailbox evidence
   requires a distinct observation. [SMTP semantics](https://www.rfc-editor.org/rfc/rfc5321.html)
   [Null MX](https://www.rfc-editor.org/info/rfc7505/)
3. Build labeled cohorts from mailboxes you control, consented confirmation
   records, or delivery outcomes you are authorized to use. Verify the live
   adapter on approved infrastructure using a holdout cohort. Track provider,
   SMTPUTF8, catch-all, greylisting, observation time, and result provenance.
   [SMTPUTF8](https://www.rfc-editor.org/rfc/rfc6531.html)
4. Keep catch-all, policy blocks, DNS timeouts, mailbox deferrals, and missing
   evidence in Review. Apply a vetted trap source where available. Track trap
   coverage separately from rule-based domain risk.
5. Release only addresses with fresh, accepted mailbox evidence, valid source
   provenance, no suppression, and a passing campaign policy. Keep a freshness
   window and record the applied rules. Measure confirmed Target coverage over
   eligible unique addresses and hard bounces over attempted Target sends.
   Track unknowns and errors by cohort before expanding the list.

## Local progress and prospect baseline

The application passed eight scoped engineering gates across the four security
items. The gates cover operator access, evidence freshness, the data flow map,
regional admission and database pinning, HTTPS enforcement, verified PostgreSQL
TLS, publication filtering, and the exercise clock. The four security items
remain open for external evidence. All 16 evidence entries require operator
review or staging or independent artifacts. All four API reliability dashboard
workflows are implemented and connected to the tenant job service. Browser
file selection requires final manual QA. The upload client and the API were
tested together with a synthetic CSV.

| Offline measurement | Count |
| --- | ---: |
| Source rows | 114,661 |
| Syntax accepted | 114,645 |
| Unique normalized addresses | 111,552 |
| Invalid syntax | 16 |
| Review decisions | 114,637 |
| Reject decisions | 24 |
| Confirmed mailboxes and Target decisions | 0 |

The local scan used the conservative profile with DNS and live mailbox probes
disabled. All 114,661 rows have unknown trap status. No messages were sent.
