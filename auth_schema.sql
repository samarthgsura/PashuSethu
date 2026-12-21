-- Login tables. They live in their own schema ("auth"), so the 12 project tables in "public" stay as they are.
-- Safe to run more than once.

CREATE SCHEMA IF NOT EXISTS auth;

-- One live OTP per phone + role + purpose. Asking again replaces the old one.
CREATE TABLE IF NOT EXISTS auth.otp_challenges (
    phone       VARCHAR(10) NOT NULL,
    role        VARCHAR(10) NOT NULL CHECK (role IN ('farmer','paravet')),
    purpose     VARCHAR(10) NOT NULL CHECK (purpose IN ('login','signup')),
    otp_hash    CHAR(64)    NOT NULL,                  -- HMAC, never the OTP itself
    attempts    INT         NOT NULL DEFAULT 0,
    expires_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (phone, role, purpose)
);

-- The browser holds a random token; we store only its hash, so a leaked table can't be used to log in.
CREATE TABLE IF NOT EXISTS auth.sessions (
    token_hash  CHAR(64)    PRIMARY KEY,
    role        VARCHAR(10) NOT NULL CHECK (role IN ('farmer','paravet','admin')),
    user_id     INT         NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS auth.rate_limits (
    key         VARCHAR(160) PRIMARY KEY,
    hits        INT          NOT NULL,
    resets_at   TIMESTAMPTZ  NOT NULL
);

-- Authenticator-app (TOTP) secret of each admin, encrypted with a key made from AUTH_SECRET.
CREATE TABLE IF NOT EXISTS auth.admin_mfa (
    admin_id    INT     PRIMARY KEY REFERENCES public.admins (admin_id) ON DELETE CASCADE,
    secret_enc  TEXT    NOT NULL,
    confirmed   BOOLEAN NOT NULL DEFAULT false,
    last_step   BIGINT  NOT NULL DEFAULT 0             -- the last code used, so no code works twice
);
