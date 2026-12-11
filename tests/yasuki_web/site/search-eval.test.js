import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { matches, normalizeName } from '../../../src/yasuki_web/static/site/search-eval.js';

const STATS = { force: 3, chi: 2, gold_cost: null };

const record = {
  card_id: 'shime_no_kami',
  name: 'Shimé no Kami',
  name_normalized: 'shime no kami',
  extended_title: 'Shimé no Kami',
  rules_text: 'Battle: Bow target unit.',
  back_rules_text: null,
  story: null,
  stats: STATS,
  back_stats: { ...STATS, force: 7 },
  is_unique: true,
  is_banned: false,
  is_flip: true,
  has_errata: false,
  keywords: ['cavalry'],
  clans: ['All Clans'],
  types: ['Personality'],
  decks: ['Dynasty'],
  prints: [
    {
      set: 'Imperial Edition',
      release_date: '1995-10-01',
      rarity: 'Rare',
      artist: 'Ada',
      flavor_text: null,
      back_flavor: 'A scroll.',
      rules_text: null,
    },
  ],
  formats: [{ name: 'Legacy', legal_from: null }],
};

describe('matches', () => {
  it('places no condition for a null predicate', () => {
    assert.equal(matches(null, record), true);
  });

  it('folds accents on both sides of a name search', () => {
    assert.equal(normalizeName('Shimé'), 'shime');
    assert.equal(matches({ type: 'Contains', field: 'name', needle: 'SHIME' }, record), true);
    assert.equal(matches({ type: 'NameIs', name: 'shime no kami' }, record), true);
  });

  it('holds both stat bounds on one face, either face', () => {
    const range = (low, high) => ({ type: 'StatRange', stat: 'force', low, high });
    assert.equal(matches(range(6, 8), record), true);
    assert.equal(matches(range(4, 6), record), false);
  });

  it('fails a bound on a dash stat, which a negation then matches', () => {
    const atMostOne = { type: 'StatRange', stat: 'gold_cost', low: null, high: 1 };
    assert.equal(matches(atMostOne, record), false);
    assert.equal(matches({ type: 'Not', child: atMostOne }, record), true);
    assert.equal(matches({ type: 'StatIsDash', stat: 'gold_cost' }, record), true);
  });

  it('counts an All Clans card in every clan and a dateless format on no timeline', () => {
    assert.equal(matches({ type: 'ClanIs', clans: ['crab'] }, record), true);
    assert.equal(
      matches({ type: 'FormatTimeline', comparison: '<', legal_from: '2100-01-01' }, record),
      false,
    );
  });

  it('reads a printing back flavor', () => {
    assert.equal(matches({ type: 'Contains', field: 'flavor', needle: 'scroll' }, record), true);
  });

  it('matches nothing for Nothing and throws on a type it does not know', () => {
    assert.equal(matches({ type: 'Nothing' }, record), false);
    assert.throws(() => matches({ type: 'Telepathy' }, record), /unknown predicate type Telepathy/);
  });

  it('throws on a flag or stat it does not know instead of reading it as false or a dash', () => {
    assert.throws(() => matches({ type: 'HasFlag', flag: 'kenshi' }, record), /unknown flag kenshi/);
    assert.throws(() => matches({ type: 'StatIsDash', stat: 'luck' }, record), /unknown stat luck/);
  });
});
