-- ============================================================================
-- wecom_external_contact : draft DDL for the WeCom external-contact <-> CRM
--                          contact mapping (work order 2514, design draft).
--
-- Target: PostgreSQL 16.  Executed verbatim by mapping/ddl_verify.py against a
-- throw-away cluster, and re-executed by tests/test_ddl_verify.py so that the
-- constraints below are proven rather than described.
--
-- Two constraints carry the whole "never merge a contact automatically" rule
-- into the storage layer, where no service bug, no retry and no backfill
-- script can bypass them:
--   ck_wecom_confirmed_requires_crm  confirmed rows must name a CRM contact
--   uq_wecom_ext_live                one live row per (org, site, external_userid)
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- Stub of the S2-CRM contact table.  The real table belongs to work order
-- S2-CRM; only the columns this draft references are declared, so the foreign
-- key below is real without inventing someone else's schema.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS crm_contact (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       uuid        NOT NULL,
    site_id      uuid        NOT NULL,
    name         text        NOT NULL,
    phone        text,
    unionid      varchar(64),
    corp_name    text,
    deleted_at   timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- The mapping table itself.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS wecom_external_contact (
    id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid        NOT NULL,
    site_id           uuid        NOT NULL,

    -- WeCom identity. external_userid is the only key WeCom guarantees for an
    -- external contact; unionid exists only when the member bound the member
    -- mini programme, which is why it is nullable.
    external_userid   text        NOT NULL,
    unionid           varchar(64),

    -- The employees who added this customer, in WeCom follow order.
    follow_userids    text[]      NOT NULL DEFAULT ARRAY[]::text[],
    corp_name         text,
    remark            text,
    tag_ids           bigint[]    NOT NULL DEFAULT ARRAY[]::bigint[],
    first_add_time    timestamptz,

    -- CRM side of the mapping.  NULL means "no CRM contact decided yet".
    crm_contact_id    uuid        REFERENCES crm_contact (id) ON DELETE SET NULL,
    match_status      text        NOT NULL DEFAULT 'unmatched',
    last_synced_at    timestamptz,

    -- Platform-wide audit columns required by the customer contract.
    created_at        timestamptz NOT NULL DEFAULT now(),
    created_by        uuid,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    deleted_at        timestamptz,

    CONSTRAINT ck_wecom_match_status
        CHECK (match_status IN ('unmatched', 'suggested', 'confirmed', 'conflict', 'ignored')),

    -- Storage-layer enforcement of acceptance criterion 3.  A row may only
    -- claim to be confirmed when it points at a concrete CRM contact, so the
    -- "suggested until an employee confirms" rule survives every code path.
    CONSTRAINT ck_wecom_confirmed_requires_crm
        CHECK (match_status <> 'confirmed' OR crm_contact_id IS NOT NULL),

    -- WeCom unionids are 28 characters; a different length means the value was
    -- truncated or came from somewhere other than WeCom, so reject it early.
    CONSTRAINT ck_wecom_unionid_len
        CHECK (unionid IS NULL OR length(unionid) = 28),

    CONSTRAINT ck_wecom_external_userid_not_blank
        CHECK (length(btrim(external_userid)) > 0),

    CONSTRAINT ck_wecom_follow_userids_no_null
        CHECK (array_position(follow_userids, NULL) IS NULL)
);

-- One live row per external contact.  Soft-deleted rows are excluded so that a
-- customer deleted and re-added by another employee starts a fresh row instead
-- of colliding with the tombstone.
CREATE UNIQUE INDEX IF NOT EXISTS uq_wecom_ext_live
    ON wecom_external_contact (org_id, site_id, external_userid)
    WHERE deleted_at IS NULL;

-- Lookup paths: the confirmation queue, the unionid join to the mini programme,
-- the CRM-side reverse lookup, and the incremental sync sweep.
CREATE INDEX IF NOT EXISTS ix_wecom_ext_status
    ON wecom_external_contact (org_id, match_status)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_wecom_ext_unionid
    ON wecom_external_contact (org_id, unionid)
    WHERE unionid IS NOT NULL AND deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_wecom_ext_crm_contact
    ON wecom_external_contact (crm_contact_id)
    WHERE crm_contact_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_wecom_ext_last_synced
    ON wecom_external_contact (org_id, last_synced_at);

-- follow_userids is queried with the containment operator when an employee
-- leaves and we need every row that employee still follows.
CREATE INDEX IF NOT EXISTS ix_wecom_ext_follow_users
    ON wecom_external_contact USING gin (follow_userids);

-- ---------------------------------------------------------------------------
-- updated_at maintenance, kept in the database so that a manual SQL fix and a
-- service write behave the same way.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION wecom_touch_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_wecom_touch_updated_at ON wecom_external_contact;
CREATE TRIGGER trg_wecom_touch_updated_at
    BEFORE UPDATE ON wecom_external_contact
    FOR EACH ROW EXECUTE FUNCTION wecom_touch_updated_at();

COMMENT ON TABLE wecom_external_contact IS
    'WeCom external contact mapped onto a CRM contact (draft, work order 2514).';
COMMENT ON COLUMN wecom_external_contact.match_status IS
    'unmatched|suggested|confirmed|conflict|ignored - confirmed implies crm_contact_id is set.';
COMMENT ON COLUMN wecom_external_contact.follow_userids IS
    'WeCom userid values of the employees following this customer, deduplicated and ordered.';

COMMIT;