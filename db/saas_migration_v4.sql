-- N3MO SaaS Pricing Migration v4 (Free Tier & Restructured Quotas)
-- Run this ONCE in Supabase SQL Editor against your production database.

ALTER TABLE subscriptions DROP CONSTRAINT IF EXISTS subscriptions_plan_type_check;
ALTER TABLE subscriptions ADD CONSTRAINT subscriptions_plan_type_check
    CHECK (plan_type IN ('none', 'free', 'standard', 'pro', 'team_basic', 'team_pro', 'enterprise'));
