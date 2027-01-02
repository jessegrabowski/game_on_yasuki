import numpy as np

HASH_ROWS = 16
HASH_COLUMNS = 16
HASH_BITS = HASH_ROWS * HASH_COLUMNS

# Integer Rec. 601 luma weights. The deck builder's pdf-import.js computes the same hash in the
# browser, so every step here is exact integer arithmetic that JavaScript reproduces bit for bit.
_LUMA_WEIGHTS = np.array([299, 587, 114], dtype=np.int64)


def _cell_edges(length: int, cells: int) -> np.ndarray:
    return np.arange(cells) * length // cells


def dhash(rgb: np.ndarray) -> str:
    """
    Difference hash of an image: whether each cell of a coarse grid is darker than its right-hand
    neighbor.

    Two renders of the same card at different resolutions or compression levels differ in a few
    bits, and two different cards in about half of them, so the Hamming distance between two
    hashes says whether they show the same card.

    Parameters
    ----------
    rgb : ndarray
        The image's pixels as uint8, with shape (height, width, 3). It must be at least
        ``HASH_ROWS`` tall and ``HASH_COLUMNS + 1`` wide.

    Returns
    -------
    digest : str
        ``HASH_BITS`` bits as lowercase hex, row by row from the top-left cell.
    """
    height, width, _ = rgb.shape
    luma = rgb.astype(np.int64) @ _LUMA_WEIGHTS

    row_edges = _cell_edges(height, HASH_ROWS)
    column_edges = _cell_edges(width, HASH_COLUMNS + 1)
    sums = np.add.reduceat(np.add.reduceat(luma, row_edges, axis=0), column_edges, axis=1)

    # Cells in a row share a height, so comparing means needs only each cell's width.
    widths = np.diff(np.append(column_edges, width))
    brighter = sums[:, 1:] * widths[:-1] > sums[:, :-1] * widths[1:]

    return np.packbits(brighter.ravel()).tobytes().hex()


def row_mask(top: float, bottom: float) -> str:
    """
    Select the hash bits of the grid rows that lie wholly within a vertical span of the image.

    Parameters
    ----------
    top, bottom : float
        The span's edges as fractions of the image height, 0 at the top.

    Returns
    -------
    mask : str
        ``HASH_BITS`` bits as lowercase hex, laid out as :func:`dhash` lays out its digest, set
        where the bit's row is inside the span.
    """
    rows = np.arange(HASH_ROWS)
    inside = (rows >= top * HASH_ROWS) & (rows + 1 <= bottom * HASH_ROWS)
    return np.packbits(np.repeat(inside, HASH_COLUMNS)).tobytes().hex()
