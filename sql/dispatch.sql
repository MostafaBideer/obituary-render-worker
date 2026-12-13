-- Obituary render dispatcher + health (2026-12-13)
--
-- The always-on worker is a private GitHub Actions workflow (one cycle per run). This file starts a run
-- when there is work, at most once every 90 seconds, and raises a stall alert when work is waiting and
-- no run has started or the last run failed.
--
-- Secrets (never in this file):
--   vault.create_secret('<fine-grained PAT, Actions: write on the worker repo>', 'render_dispatch_token');
--   vault.create_secret('<owner/repo>', 'render_dispatch_repo');      e.g. MostafaBideer/obituary-render-worker
--   vault.create_secret('<workflow file name>', 'render_dispatch_workflow');   e.g. render.yml

create table if not exists public.render_dispatch_log (
  id          bigserial primary key,
  requested_at timestamptz not null default now(),
  reason      text not null,
  http_id     bigint
);
create index if not exists render_dispatch_log_requested on public.render_dispatch_log (requested_at desc);

create or replace function public.render_secret(p_name text) returns text
language sql security definer as $$
  select decrypted_secret from vault.decrypted_secrets where name = p_name
$$;

-- Is there a case the worker should pick up right now?
create or replace function public.render_work_pending() returns boolean
language sql stable as $$
  select exists (
    select 1
      from public.intake_submissions s
     where s.state = 'validation_pending'
       and s.case_id is null
       and s.test_only = 0
       and not exists (select 1 from public.intake_preview_jobs j where j.submission_id = s.id)
       and exists (select 1 from public.intake_outbox o where o.submission_id = s.id and o.state = 'pending')
       and not exists (select 1 from public.case_registry cr
                        join public.owner_registry_deletions d on d.registry_id = cr.id
                       where cr.submission_id = s.id and d.restored_at is null)
       and exists (select 1 from public.owner_settings os where os.id = 1 and os.render_paused = 0)
  )
$$;

-- One minute of work: retry what can be retried, then start a worker run if a case is waiting.
create or replace function public.render_tick()
returns jsonb
language plpgsql
security definer
as $$
declare
  watchdog jsonb;
  pending  boolean;
  last_at  timestamptz;
  tok      text;
  repo     text;
  wf       text;
  req_id   bigint;
begin
  watchdog := public.render_watchdog(1);
  pending  := public.render_work_pending();

  if not pending then
    return jsonb_build_object('watchdog', watchdog, 'dispatched', false, 'reason', 'no_work', 'at', now());
  end if;

  select max(requested_at) into last_at from public.render_dispatch_log;
  if last_at is not null and last_at > now() - interval '90 seconds' then
    return jsonb_build_object('watchdog', watchdog, 'dispatched', false, 'reason', 'recent_dispatch', 'at', now());
  end if;

  -- A submission the worker can see but can never claim (a gate blocks it before it is ever claimed)
  -- keeps render_work_pending() true forever. Never let that burn runner minutes: cap the dispatches
  -- per half hour and say so once, so it reaches the owner instead of spinning.
  if (select count(*) from public.render_dispatch_log where requested_at > now() - interval '30 minutes') >= 10 then
    insert into public.stall_alerts (submission_id, reason, waited_s)
    select s.id, 'render_dispatch_throttled', 0
      from public.intake_submissions s
     where s.state = 'validation_pending' and s.case_id is null and s.test_only = 0
       and not exists (select 1 from public.intake_preview_jobs j where j.submission_id = s.id)
       and not exists (select 1 from public.stall_alerts a
                        where a.submission_id = s.id and a.reason = 'render_dispatch_throttled' and not a.acked)
     limit 1;
    return jsonb_build_object('watchdog', watchdog, 'dispatched', false, 'reason', 'throttled', 'at', now());
  end if;

  tok  := public.render_secret('render_dispatch_token');
  repo := public.render_secret('render_dispatch_repo');
  wf   := coalesce(public.render_secret('render_dispatch_workflow'), 'render.yml');

  if tok is null or repo is null then
    insert into public.stall_alerts (submission_id, reason, waited_s)
    select s.id, 'render_dispatch_unconfigured', 0
      from public.intake_submissions s
     where s.state = 'validation_pending' and s.case_id is null and s.test_only = 0
       and not exists (select 1 from public.intake_preview_jobs j where j.submission_id = s.id)
       and not exists (select 1 from public.stall_alerts a
                        where a.submission_id = s.id and a.reason = 'render_dispatch_unconfigured' and not a.acked)
     limit 1;
    return jsonb_build_object('watchdog', watchdog, 'dispatched', false, 'reason', 'no_token', 'at', now());
  end if;

  select net.http_post(
    url     := 'https://api.github.com/repos/' || repo || '/actions/workflows/' || wf || '/dispatches',
    headers := jsonb_build_object(
                 'Authorization', 'Bearer ' || tok,
                 'Accept', 'application/vnd.github+json',
                 'content-type', 'application/json',
                 'User-Agent', 'obituary-render-watchdog'),
    body    := jsonb_build_object('ref', 'main'),
    timeout_milliseconds := 15000
  ) into req_id;

  insert into public.render_dispatch_log (reason, http_id) values ('work_pending', req_id);

  return jsonb_build_object('watchdog', watchdog, 'dispatched', true, 'http_id', req_id, 'at', now());
end;
$$;
