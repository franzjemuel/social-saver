import asyncio
import re
import time

POLL_SECONDS = 5
POLL_INTERVAL = 0.5

# pgmq.read() cannot filter on the jobs table, and every read raises read_ct,
# which the worker uses as its attempt count. This is the same locked
# select/update that pgmq.read() performs, restricted to eligible messages, so a
# held message is never read, delayed or charged an attempt. Messages without a
# matching job stay eligible because the worker quarantines or archives them.
# The pattern must accept only text that PostgreSQL can cast, or one bad message
# would fail every claim. It allows 32 hex digits with optional hyphens after
# digits 8, 12, 16 and 20, all of which uuid accepts.
CLAIM_ALLOWED = """
with eligible as (
  select m.msg_id
  from pgmq."q_{queue}" m
  left join jobs j on j.id = case
    when m.message->>'job_id' ~ '^[0-9a-fA-F]{{8}}-?([0-9a-fA-F]{{4}}-?){{3}}[0-9a-fA-F]{{12}}$'
    then (m.message->>'job_id')::uuid end
  where m.vt <= clock_timestamp()
    and (j.id is null or j.job_type = any($1::text[]))
  order by m.msg_id
  limit $2
  for update of m skip locked
)
update pgmq."q_{queue}" m
set vt = clock_timestamp() + make_interval(secs => $3), read_ct = m.read_ct + 1
from eligible
where m.msg_id = eligible.msg_id
returning m.msg_id, m.read_ct, m.enqueued_at, m.vt, m.message
"""


class JobQueue:
    def __init__(self, pool, queue_name="media_jobs", visibility_seconds=60):
        self.pool = pool
        self.queue_name = queue_name
        self.visibility_seconds = visibility_seconds

    async def send(self, job_id: str):
        async with self.pool.acquire() as con:
            return await con.fetchval(
                "select * from pgmq.send($1, jsonb_build_object('version',1,'job_id',$2::text), 0)",
                self.queue_name, job_id
            )

    async def claim(self, qty=1):
        async with self.pool.acquire() as con:
            return await con.fetch(
                "select * from pgmq.read_with_poll($1,$2,$3,5,100)",
                self.queue_name, self.visibility_seconds, qty
            )

    async def claim_allowed(self, job_types, qty=1):
        """Claim only messages whose job type is allowed; never read the others."""
        if not job_types:
            return []
        if not re.fullmatch(r"[a-z0-9_]+", self.queue_name):
            raise ValueError("invalid queue name")
        sql = CLAIM_ALLOWED.format(queue=self.queue_name)
        deadline = time.monotonic() + POLL_SECONDS
        while True:
            async with self.pool.acquire() as con:
                rows = await con.fetch(sql, sorted(job_types), qty, self.visibility_seconds)
            if rows or time.monotonic() >= deadline:
                return rows
            await asyncio.sleep(POLL_INTERVAL)

    async def archive(self, msg_id: int):
        async with self.pool.acquire() as con:
            return await con.fetchval(
                "select pgmq.archive($1::text,$2::bigint)", self.queue_name, msg_id
            )

    async def extend_visibility(self, msg_id: int, seconds: int):
        async with self.pool.acquire() as con:
            return await con.fetchrow(
                "select * from pgmq.set_vt($1::text,$2::bigint,$3::integer)",
                self.queue_name,
                msg_id,
                seconds,
            )

    async def send_dead_letter(self, payload: dict):
        async with self.pool.acquire() as con:
            return await con.fetchval(
                "select * from pgmq.send('dead_letter_jobs', $1::jsonb, 0)", payload
            )
