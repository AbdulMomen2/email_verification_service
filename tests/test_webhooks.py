from uuid import uuid4

from oikko_email.jobs.webhooks import signature, verify_signature


def test_webhook_signature_binds_event_body_and_fresh_timestamp():
    secret = b"synthetic-test-key-for-callbacks"
    timestamp = 1_701_000_000
    event_id = str(uuid4())
    body = b'{"type":"verification.job.terminal.v1"}'
    signed = signature(secret, timestamp, event_id, body)
    assert verify_signature(secret, str(timestamp), event_id, signed, body, now=timestamp)
    assert not verify_signature(secret, str(timestamp), event_id, signed, body, now=timestamp + 301)
    assert not verify_signature(secret, str(timestamp), event_id, signed, body, now=timestamp - 301)
    assert not verify_signature(secret, str(timestamp), str(uuid4()), signed, body, now=timestamp)
    assert not verify_signature(
        secret, str(timestamp), event_id, signed, body + b" ", now=timestamp
    )
    assert not verify_signature(secret, "", event_id, signed, body, now=timestamp)
