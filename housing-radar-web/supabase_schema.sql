-- 上海保租房换房作战台 · Supabase 多用户表结构与 RLS 行级安全策略
-- 幂等可重复执行；三张表全部按 owner_id = auth.uid() 隔离，anon 角色无任何表读写权限。

create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  name text not null default '我的保租房档案',
  is_active boolean not null default true,
  workplace text not null default '',
  current_rent numeric,
  current_area numeric,
  family jsonb not null default '{}'::jsonb,
  preferences jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists profiles_owner_created_idx on public.profiles (owner_id, created_at);

create table if not exists public.settings (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  amap_web_key text not null default '',
  commute_cache jsonb not null default '{}'::jsonb,
  commute_date text not null default '',
  commute_stale boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists settings_owner_unique on public.settings (owner_id);

create table if not exists public.build_years (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  project_name text not null,
  project_key text not null default '',
  built_year integer,
  source_url text not null default '',
  source_date text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists build_years_owner_name_unique on public.build_years (owner_id, project_name);
create index if not exists build_years_owner_key_idx on public.build_years (owner_id, project_key);

-- 权限：匿名角色撤销全部表权限（未登录直接 401，绝不暴露任何用户数据）；已登录角色授予 DML，由 RLS 限制只能看自己
revoke all on table public.profiles, public.settings, public.build_years from anon;
grant select, insert, update, delete on table public.profiles, public.settings, public.build_years to authenticated;
grant usage on schema public to anon, authenticated;

alter table public.profiles enable row level security;
alter table public.settings enable row level security;
alter table public.build_years enable row level security;
alter table public.profiles force row level security;
alter table public.settings force row level security;
alter table public.build_years force row level security;

drop policy if exists profiles_select_own on public.profiles;
drop policy if exists profiles_insert_own on public.profiles;
drop policy if exists profiles_update_own on public.profiles;
drop policy if exists profiles_delete_own on public.profiles;
create policy profiles_select_own on public.profiles for select to authenticated using (auth.uid() is not null and owner_id = auth.uid());
create policy profiles_insert_own on public.profiles for insert to authenticated with check (auth.uid() is not null and owner_id = auth.uid());
create policy profiles_update_own on public.profiles for update to authenticated using (auth.uid() is not null and owner_id = auth.uid()) with check (auth.uid() is not null and owner_id = auth.uid());
create policy profiles_delete_own on public.profiles for delete to authenticated using (auth.uid() is not null and owner_id = auth.uid());

drop policy if exists settings_select_own on public.settings;
drop policy if exists settings_insert_own on public.settings;
drop policy if exists settings_update_own on public.settings;
drop policy if exists settings_delete_own on public.settings;
create policy settings_select_own on public.settings for select to authenticated using (auth.uid() is not null and owner_id = auth.uid());
create policy settings_insert_own on public.settings for insert to authenticated with check (auth.uid() is not null and owner_id = auth.uid());
create policy settings_update_own on public.settings for update to authenticated using (auth.uid() is not null and owner_id = auth.uid()) with check (auth.uid() is not null and owner_id = auth.uid());
create policy settings_delete_own on public.settings for delete to authenticated using (auth.uid() is not null and owner_id = auth.uid());

drop policy if exists build_years_select_own on public.build_years;
drop policy if exists build_years_insert_own on public.build_years;
drop policy if exists build_years_update_own on public.build_years;
drop policy if exists build_years_delete_own on public.build_years;
create policy build_years_select_own on public.build_years for select to authenticated using (auth.uid() is not null and owner_id = auth.uid());
create policy build_years_insert_own on public.build_years for insert to authenticated with check (auth.uid() is not null and owner_id = auth.uid());
create policy build_years_update_own on public.build_years for update to authenticated using (auth.uid() is not null and owner_id = auth.uid()) with check (auth.uid() is not null and owner_id = auth.uid());
create policy build_years_delete_own on public.build_years for delete to authenticated using (auth.uid() is not null and owner_id = auth.uid());

notify pgrst, 'reload schema';

-- ============================================================
-- 开放多用户个人推送说明（无需新增列或改 RLS）：
-- 每个登录用户在「设置」页开启「我的 Server酱 微信推送」后，前端写入本人 profiles.preferences JSONB 内的 push 对象：
--   preferences.push = {
--     enabled: true, serverchan_key: "SCT...",
--     notices: true, opps: true, gov_web: true,
--     gov_strict_numbers: true, gov_no_ssb: true
--   }
-- 筛选条件一律取该档案 preferences 本身（意向户型 bedroom_types、面积上下限 min_area/max_area、
-- 分户型租金上限 rent_max_1br/2br/3br、排除区 exclude_districts、房龄/通勤门槛与开关）。
-- 行级安全（RLS）保持 user_id = auth.uid() 不变：浏览器端任何人都读不到别人的 SendKey 或偏好。
-- 后台 GitHub Actions 定时任务若要读取所有开启推送的用户档案并代发，需由仓库所有者在
-- GitHub → Settings → Secrets and variables → Actions 添加机密 SUPABASE_SERVICE_ROLE_KEY
-- （值取自 Supabase Dashboard → Project Settings → API Keys → service_role / secret key，绝不放前端 config.js）。
-- 未配置该 Secret 时，后台只按 housing-radar-web/push_preferences.json 向全局 SERVERCHAN_KEY 做维护者兜底推送。
-- ============================================================
