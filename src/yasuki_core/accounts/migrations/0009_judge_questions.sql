-- Every question a player put to the rules judge with "@judge" in a room's chat, and what the judge
-- answered, kept so that a reviewer can write the correct ruling beside it. A reviewed row is an
-- evaluation case for the judge. Deleting an account keeps its questions with no account attached.
CREATE TABLE IF NOT EXISTS judge_questions (
    id                 bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asked_at           timestamptz NOT NULL DEFAULT now(),
    user_id            bigint      REFERENCES users (id) ON DELETE SET NULL,
    room_id            text        NOT NULL,
    question           text        NOT NULL,
    model              text        NOT NULL,
    rulebook           text        NOT NULL,
    rulebook_version   text        NOT NULL,
    -- The judge's answer. All four are null when the call failed, and error says why.
    kind               text,
    confidence         text,
    answer             text,
    citations          text[],
    error              text,
    input_tokens       integer,
    cache_write_tokens integer,
    cache_read_tokens  integer,
    output_tokens      integer,
    seconds            real        NOT NULL,
    reviewed_ruling    text,
    reviewed_at        timestamptz
);

CREATE INDEX IF NOT EXISTS idx_judge_questions_asked_at ON judge_questions (asked_at);
