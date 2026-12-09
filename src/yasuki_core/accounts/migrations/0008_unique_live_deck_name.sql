-- Saving a deck under a name its owner already has now overwrites that deck. Before, every save
-- inserted a new row, so some owners hold several live decks with one name. Keep the most recently
-- edited copy of each and soft-delete the rest, which leaves them recoverable by clearing
-- deleted_at. Then let the database refuse a second live deck with the same name.
UPDATE decks SET deleted_at = now()
WHERE id IN (
    SELECT id FROM (
        SELECT id, row_number() OVER (
            PARTITION BY owner_id, name ORDER BY updated_at DESC, id DESC
        ) AS recency
        FROM decks
        WHERE deleted_at IS NULL
    ) ranked
    WHERE recency > 1
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_decks_owner_live_name
    ON decks (owner_id, name) WHERE deleted_at IS NULL;
