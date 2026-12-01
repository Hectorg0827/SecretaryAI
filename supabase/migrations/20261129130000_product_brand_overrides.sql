-- Lion BI: owner/manager-set brand for a QuickBooks product (item).
-- QuickBooks has no brand field; the sales report uses the item's parent /
-- category name as an automatic brand and this table to correct or set it.
-- brand NULL means "use the automatic QuickBooks brand again".
CREATE TABLE IF NOT EXISTS product_brand_overrides (
    company_id  UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    item_id     TEXT NOT NULL CHECK (length(item_id) BETWEEN 1 AND 64),
    brand       TEXT CHECK (brand IS NULL OR length(btrim(brand)) BETWEEN 1 AND 80),
    updated_by  UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, item_id)
);

ALTER TABLE product_brand_overrides ENABLE ROW LEVEL SECURITY;

-- No browser/public policies: all access goes through the server's role check
-- and an explicit company_id filter. No DELETE: clearing sets brand to NULL.
REVOKE ALL ON product_brand_overrides FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON product_brand_overrides TO service_role;
