# Load test, 17 December 2026

`oikko-email load-test`: 2,000 clients, 499,798 leads in 2,008 lists (the largest 100,000),
uploaded over 7 minutes, against simulated mail servers: honest, accept-all, greylisting, slow,
refusing, and dead companies. Four worker processes, eight sending addresses, on an 8-core
laptop. During the run 45 workers were killed and the database was stopped without warning once.

**It proves the machinery. It says nothing about accuracy on real mail servers.**

| Must hold | Target | Result |
| --- | --- | --- |
| All lists finished | yes | yes |
| Leads lost or counted twice | 0 | 0 |
| Wrong answers (against the simulated truth) | 0 | 0 |
| Leads left without an answer that had one | up to 1% | 0% |
| Clients whose credits differ from their verified emails | 0 | 0 |
| Limits exceeded, as counted by the mail servers | 0 | 0 |
| Rows seen by another client | 0 | 0 |
| Ordinary lists stopped for quality | 0 | 0 |
| A 100-lead list beside the 100,000 list | up to 3x its time alone | 1.2x |
| Single lookups answered within 8 s | 95% | 98.7% |
| Finish estimates within 30% (lists over 1,000 leads) | all | **0 of 57** |

## The miss: finish estimates

Right after the uploads, the estimates were about three times too long, never too short. The
queue answered 3,500 leads a minute while lists were still arriving and up to 15,000 later, when
many addresses had been answered before. The speed is now measured over the last 3 minutes
instead of 10, so estimates shown during the work follow sooner. This change has not been
measured at full size, and a first estimate cannot know how many answers will be reused.

## What it means for capacity

- 46 minutes in total, 10,800 leads a minute. The software is not the limit; the daily caps of
  the sending addresses are.
- 0.55 recipients asked per lead. That is far better than real life: the simulated clients share
  many of the same companies and people. Without reuse it is about 1.4.
- A new address may ask 300 recipients a day. At 1.4 per lead that is about 200 leads a day, and
  about 14,000 at the highest cap of 20,000.

## What it found (all fixed)

- Mailboxes behind greylisting servers always ended as `unknown`, because the random control
  address was new at every retry.
- Good large lists were stopped as "mostly dead": saved answers for living addresses were left
  out of the share.
- One global lock held up all workers; a small list took 3.5 times as long beside a large one.
- A killed worker kept its places at mail servers for 10 minutes.

## Run it again

```sh
uv run --locked oikko-email load-test /path/with/5GB/free
```

A version with 50 clients is part of the normal tests (`tests/test_load.py`).
