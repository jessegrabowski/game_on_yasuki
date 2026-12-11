// Evaluates a parsed card search in the browser. The server parses a query into a predicate tree
// (yasuki_core.search.query, encoded by predicate_json) and the card database supplies one search
// record per card (query_search_records). Each predicate type here means exactly what the SQL
// compiler makes it mean, and the query corpus holds the two to identical results.

// Fold a name the way search compares names: decomposed, combining marks dropped, lowercased, as
// yasuki_core.install.utils.normalize_name folds it.
export const normalizeName = (text) =>
  text.normalize('NFKD').replace(/\p{Mn}/gu, '').toLowerCase();

const contains = (text, needle) => text != null && text.toLowerCase().includes(needle);

const COMPARE = {
  '>': (a, b) => a > b,
  '>=': (a, b) => a >= b,
  '<': (a, b) => a < b,
  '<=': (a, b) => a <= b,
};

// An absent bound places no condition. A present one fails on a dash (null) stat, as SQL's NULL
// comparison does.
const withinBounds = (value, low, high) =>
  (low == null || (value != null && value >= low)) &&
  (high == null || (value != null && value <= high));

const FLAG_FIELDS = {
  unique: 'is_unique',
  banned: 'is_banned',
  flip: 'is_flip',
  errata: 'has_errata',
};

const ALL_CLANS = 'all clans';

// Look up a flag or stat a predicate names, throwing on one the record lacks, so a name this file
// does not know fails loudly instead of reading undefined as false or as a dash.
function lookup(fields, name, kind) {
  if (!(name in fields)) throw new Error(`unknown ${kind} ${name}`);
  return fields[name];
}

const releaseYear = (print) =>
  print.release_date == null ? null : Number(print.release_date.slice(0, 4));

function rulesTexts(record) {
  const printed = record.prints.map((print) => print.rules_text);
  return [record.rules_text, record.back_rules_text, ...printed];
}

function containsText(field, needle, record) {
  const lowered = needle.toLowerCase();
  const anyContains = (texts) => texts.some((text) => contains(text, lowered));
  switch (field) {
    case 'bare':
      return anyContains([record.extended_title, record.card_id, ...rulesTexts(record)]);
    case 'name':
      return contains(record.name_normalized, normalizeName(needle));
    case 'rules_text':
      return anyContains(rulesTexts(record));
    case 'story':
      return contains(record.story, lowered);
    case 'artist':
      return anyContains(record.prints.map((print) => print.artist));
    case 'flavor':
      // SQL joins a printing's two flavor texts with a space, so a needle may span them.
      return anyContains(
        record.prints.map((print) => `${print.flavor_text ?? ''} ${print.back_flavor ?? ''}`),
      );
    default:
      throw new Error(`unknown text field ${field}`);
  }
}

const EVALUATORS = {
  And: (p, record) => p.children.every((child) => matches(child, record)),
  Or: (p, record) => p.children.some((child) => matches(child, record)),
  Not: (p, record) => !matches(p.child, record),
  Nothing: () => false,
  Contains: (p, record) => containsText(p.field, p.needle, record),
  NameIs: (p, record) =>
    record.name.toLowerCase() === p.name.toLowerCase() ||
    record.name_normalized === normalizeName(p.name),
  HasKeyword: (p, record) => record.keywords.includes(p.keyword),
  HasFlag: (p, record) => record[lookup(FLAG_FIELDS, p.flag, 'flag')],
  TypeIs: (p, record) => record.types.includes(p.card_type),
  DeckIs: (p, record) => record.decks.includes(p.deck),
  ClanIs: (p, record) =>
    record.clans.some((clan) => {
      const lowered = clan.toLowerCase();
      return lowered === ALL_CLANS || p.clans.includes(lowered);
    }),
  RarityIs: (p, record) => record.prints.some((print) => p.rarities.includes(print.rarity)),
  StatRange: (p, record) =>
    withinBounds(lookup(record.stats, p.stat, 'stat'), p.low, p.high) ||
    withinBounds(record.back_stats?.[p.stat] ?? null, p.low, p.high),
  StatIsDash: (p, record) => lookup(record.stats, p.stat, 'stat') == null,
  InSet: (p, record) => record.prints.some((print) => p.sets.includes(print.set)),
  SetReleased: (p, record) =>
    record.prints.some(
      (print) =>
        print.release_date != null && COMPARE[p.comparison](print.release_date, p.release_date),
    ),
  InFormat: (p, record) => record.formats.some((format) => p.formats.includes(format.name)),
  FormatTimeline: (p, record) =>
    record.formats.some(
      (format) =>
        format.legal_from != null && COMPARE[p.comparison](format.legal_from, p.legal_from),
    ),
  ReleaseYear: (p, record) =>
    record.prints.some(
      (print) => print.set != null && withinBounds(releaseYear(print), p.low, p.high),
    ),
};

// Whether `record` satisfies `predicate`. A null predicate places no condition. An unknown
// predicate type throws, so a server that grows a type this file lacks fails loudly.
export function matches(predicate, record) {
  if (predicate == null) return true;
  const evaluate = EVALUATORS[predicate.type];
  if (evaluate === undefined) throw new Error(`unknown predicate type ${predicate.type}`);
  return evaluate(predicate, record);
}
