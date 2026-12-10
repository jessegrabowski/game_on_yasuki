import psycopg


def record_judge_question(
    conn: psycopg.Connection,
    *,
    user_id: int,
    room_id: str,
    question: str,
    model: str,
    rulebook: str,
    rulebook_version: str,
    kind: str | None,
    confidence: str | None,
    answer: str | None,
    citations: list[str] | None,
    error: str | None,
    input_tokens: int | None,
    cache_write_tokens: int | None,
    cache_read_tokens: int | None,
    output_tokens: int | None,
    seconds: float,
) -> int:
    """
    Record one question put to the rules judge and what it answered, returning the row's id.

    Parameters
    ----------
    conn : psycopg.Connection
        An open accounts-database connection.
    user_id : int
        The account that asked.
    room_id : str
        The room it was asked in.
    question : str
        The question as the player typed it.
    model : str
        The model that judged it.
    rulebook : str
        The name of the rulebook the judge ruled from.
    rulebook_version : str
        The version of that rulebook.
    kind, confidence, answer : str or None
        The judge's answer, or None when the call failed.
    citations : list of str or None
        The section and card ids the answer cites, or None when the call failed.
    error : str or None
        Why the call failed, or None when it answered.
    input_tokens, cache_write_tokens, cache_read_tokens, output_tokens : int or None
        The call's token usage, or None when it failed before the model answered.
    seconds : float
        How long the call took.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO judge_questions (
                user_id, room_id, question, model, rulebook, rulebook_version, kind, confidence,
                answer, citations, error, input_tokens, cache_write_tokens, cache_read_tokens,
                output_tokens, seconds
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                user_id,
                room_id,
                question,
                model,
                rulebook,
                rulebook_version,
                kind,
                confidence,
                answer,
                citations,
                error,
                input_tokens,
                cache_write_tokens,
                cache_read_tokens,
                output_tokens,
                seconds,
            ),
        )
        return cur.fetchone()["id"]
