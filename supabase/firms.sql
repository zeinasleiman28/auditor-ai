-- Auditor AI: audit firms, their members and invitations (ADR 0009).
--
-- Paste the whole file into the Supabase SQL editor and run it once per project; running it
-- again is safe. The tables live in a schema the Supabase API does not expose, with row-level
-- security on and no policy, so nothing can read or write them directly. The only way in is
-- the functions at the end, which check who is calling (a Google sign-in) and what that
-- person may do. Each refusal is one fixed word the app maps to its own message:
-- not_allowed, not_found, invalid, exists, limit.
--
-- No trial balance data is ever stored here: only firm names, member emails and roles.

create schema if not exists auditor_private;
revoke all on schema auditor_private from public, anon, authenticated;

create table if not exists auditor_private.firms (
  id uuid primary key default gen_random_uuid(),
  name text not null check (char_length(name) between 1 and 100),
  owner_id uuid not null references auth.users (id) on delete cascade,
  created_at timestamptz not null default now()
);

create table if not exists auditor_private.firm_members (
  firm_id uuid not null references auditor_private.firms (id) on delete cascade,
  user_id uuid not null references auth.users (id) on delete cascade,
  email text not null,
  role text not null check (role in ('owner', 'member')),
  added_at timestamptz not null default now(),
  primary key (firm_id, user_id)
);

create table if not exists auditor_private.firm_invitations (
  id uuid primary key default gen_random_uuid(),
  firm_id uuid not null references auditor_private.firms (id) on delete cascade,
  email text not null check (email = lower(email) and char_length(email) between 3 and 254),
  invited_by uuid not null references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (firm_id, email)
);

alter table auditor_private.firms enable row level security;
alter table auditor_private.firm_members enable row level security;
alter table auditor_private.firm_invitations enable row level security;
revoke all on all tables in schema auditor_private from public, anon, authenticated;

-- Helpers: not reachable through the API (private schema, no grant).

create or replace function auditor_private.refuse(reason text) returns void
language plpgsql set search_path = '' as $$
begin
  raise exception using errcode = 'P0001', message = reason;
end $$;

create or replace function auditor_private.caller_email() returns text
language plpgsql stable set search_path = '' as $$
declare
  claims jsonb := auth.jwt();
begin
  -- Only a Google sign-in counts: its email was verified by Google. A password sign-up,
  -- if someone turned it on in the project, could claim any address.
  if auth.uid() is null
     or claims -> 'app_metadata' ->> 'provider' is distinct from 'google'
     or coalesce(claims ->> 'email', '') = '' then
    perform auditor_private.refuse('not_allowed');
  end if;
  return lower(claims ->> 'email');
end $$;

create or replace function auditor_private.require_owner(target_firm uuid) returns void
language plpgsql stable set search_path = '' as $$
declare
  caller_role text;
begin
  perform auditor_private.caller_email();
  select m.role into caller_role
    from auditor_private.firm_members m
    where m.firm_id = target_firm and m.user_id = auth.uid();
  if caller_role is null then
    perform auditor_private.refuse('not_found');  -- a stranger learns nothing about the firm
  elsif caller_role <> 'owner' then
    perform auditor_private.refuse('not_allowed');
  end if;
end $$;

revoke all on all functions in schema auditor_private from public, anon, authenticated;

-- The API: one function per action. security definer runs them as the table owner, so each
-- one checks the caller itself before touching a row.

create or replace function public.create_firm(firm_name text) returns uuid
language plpgsql security definer set search_path = '' as $$
declare
  caller_mail text := auditor_private.caller_email();
  clean text := btrim(firm_name);
  new_firm uuid;
begin
  if clean is null or char_length(clean) not between 1 and 100
     or clean ~ '[[:cntrl:]‪-‮⁦-⁩]' then
    perform auditor_private.refuse('invalid');
  end if;
  if (select count(*) from auditor_private.firms f where f.owner_id = auth.uid()) >= 20 then
    perform auditor_private.refuse('limit');
  end if;
  insert into auditor_private.firms (name, owner_id)
    values (clean, auth.uid())
    returning id into new_firm;
  insert into auditor_private.firm_members (firm_id, user_id, email, role)
    values (new_firm, auth.uid(), caller_mail, 'owner');
  return new_firm;
end $$;

create or replace function public.my_firms() returns jsonb
language sql stable security definer set search_path = '' as $$
  select coalesce(
    jsonb_agg(jsonb_build_object('id', f.id, 'name', f.name, 'role', m.role)
              order by f.name, f.id),
    '[]'::jsonb)
  from auditor_private.firm_members m
  join auditor_private.firms f on f.id = m.firm_id
  where m.user_id = auth.uid()
$$;

create or replace function public.my_invitations() returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  caller_mail text := auditor_private.caller_email();
begin
  return (
    select coalesce(
      jsonb_agg(jsonb_build_object('id', i.id, 'firm_name', f.name, 'invited_by', o.email)
                order by i.created_at, i.id),
      '[]'::jsonb)
    from auditor_private.firm_invitations i
    join auditor_private.firms f on f.id = i.firm_id
    join auditor_private.firm_members o on o.firm_id = f.id and o.role = 'owner'
    where i.email = caller_mail
  );
end $$;

create or replace function public.firm_roster(target_firm uuid) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
  perform auditor_private.require_owner(target_firm);
  return jsonb_build_object(
    'members', (
      select coalesce(
        jsonb_agg(jsonb_build_object('user_id', m.user_id, 'email', m.email, 'role', m.role)
                  order by m.role desc, m.email),
        '[]'::jsonb)
      from auditor_private.firm_members m
      where m.firm_id = target_firm),
    'invitations', (
      select coalesce(
        jsonb_agg(jsonb_build_object('id', i.id, 'email', i.email) order by i.email),
        '[]'::jsonb)
      from auditor_private.firm_invitations i
      where i.firm_id = target_firm));
end $$;

create or replace function public.invite(target_firm uuid, invitee_email text) returns uuid
language plpgsql security definer set search_path = '' as $$
declare
  clean text := lower(btrim(invitee_email));
  new_invitation uuid;
begin
  perform auditor_private.require_owner(target_firm);
  if clean is null or char_length(clean) not between 3 and 254
     or clean !~ '^[^@[:space:][:cntrl:]]+@[^@[:space:][:cntrl:]]+\.[^@[:space:][:cntrl:]]+$' then
    perform auditor_private.refuse('invalid');
  end if;
  if exists (select 1 from auditor_private.firm_members m
             where m.firm_id = target_firm and m.email = clean) then
    perform auditor_private.refuse('exists');
  end if;
  if (select count(*) from auditor_private.firm_invitations i
      where i.firm_id = target_firm) >= 100 then
    perform auditor_private.refuse('limit');
  end if;
  insert into auditor_private.firm_invitations (firm_id, email, invited_by)
    values (target_firm, clean, auth.uid())
    on conflict (firm_id, email) do nothing
    returning id into new_invitation;
  if new_invitation is null then
    perform auditor_private.refuse('exists');
  end if;
  return new_invitation;
end $$;

create or replace function public.revoke_invitation(target_firm uuid, invitation uuid)
returns void
language plpgsql security definer set search_path = '' as $$
declare
  removed integer;
begin
  perform auditor_private.require_owner(target_firm);
  delete from auditor_private.firm_invitations i
    where i.id = invitation and i.firm_id = target_firm;
  get diagnostics removed = row_count;
  if removed = 0 then
    perform auditor_private.refuse('not_found');
  end if;
end $$;

create or replace function public.accept_invitation(invitation uuid) returns uuid
language plpgsql security definer set search_path = '' as $$
declare
  caller_mail text := auditor_private.caller_email();
  joined uuid;
begin
  -- Deleting first makes two accepts of one invitation safe: only one finds the row.
  delete from auditor_private.firm_invitations i
    where i.id = invitation and i.email = caller_mail
    returning i.firm_id into joined;
  if joined is null then
    perform auditor_private.refuse('not_found');
  end if;
  insert into auditor_private.firm_members (firm_id, user_id, email, role)
    values (joined, auth.uid(), caller_mail, 'member')
    on conflict (firm_id, user_id) do nothing;
  return joined;
end $$;

create or replace function public.decline_invitation(invitation uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare
  caller_mail text := auditor_private.caller_email();
  removed integer;
begin
  delete from auditor_private.firm_invitations i
    where i.id = invitation and i.email = caller_mail;
  get diagnostics removed = row_count;
  if removed = 0 then
    perform auditor_private.refuse('not_found');
  end if;
end $$;

create or replace function public.remove_member(target_firm uuid, member uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare
  removed integer;
begin
  perform auditor_private.require_owner(target_firm);
  delete from auditor_private.firm_members m
    where m.firm_id = target_firm and m.user_id = member and m.role <> 'owner';
  get diagnostics removed = row_count;
  if removed = 0 then
    perform auditor_private.refuse('not_found');  -- the owner cannot be removed (phase 1)
  end if;
end $$;

revoke all on function
  public.create_firm(text),
  public.my_firms(),
  public.my_invitations(),
  public.firm_roster(uuid),
  public.invite(uuid, text),
  public.revoke_invitation(uuid, uuid),
  public.accept_invitation(uuid),
  public.decline_invitation(uuid),
  public.remove_member(uuid, uuid)
from public, anon;

grant execute on function
  public.create_firm(text),
  public.my_firms(),
  public.my_invitations(),
  public.firm_roster(uuid),
  public.invite(uuid, text),
  public.revoke_invitation(uuid, uuid),
  public.accept_invitation(uuid),
  public.decline_invitation(uuid),
  public.remove_member(uuid, uuid)
to authenticated;
