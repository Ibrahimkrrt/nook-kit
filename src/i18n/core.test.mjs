import test from 'node:test';
import assert from 'node:assert/strict';
import { createI18n } from './core.js';

const messages = {
  en: { tour: { next: 'Next', only_en: 'Only English' } },
  fr: { tour: { next: 'Suivant' } },
};
const languages = ['en', 'fr'];
const fakeStorage = (initial) => {
  const data = new Map(initial ? [['nook.locale', initial]] : []);
  return { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v), data };
};
const make = (storage, navigatorLanguage) =>
  createI18n({ messages, languages, fallback: 'en', storage, navigatorLanguage });

test('stored fr starts in fr', () => {
  assert.equal(make(fakeStorage('fr'), 'en-US').language(), 'fr');
});
test('empty storage and fr-FR starts in fr', () => {
  assert.equal(make(fakeStorage(), 'fr-FR').language(), 'fr');
});
test('empty storage and en-US starts in en', () => {
  assert.equal(make(fakeStorage(), 'en-US').language(), 'en');
});
test('unsupported browser language uses fallback', () => {
  assert.equal(make(fakeStorage(), 'de-DE').language(), 'en');
});
test('stored language that is not available is ignored', () => {
  assert.equal(make(fakeStorage('de'), 'fr-FR').language(), 'fr');
});
test('setLanguage persists under nook.locale', () => {
  const storage = fakeStorage();
  make(storage, 'en-US').setLanguage('fr');
  assert.equal(storage.data.get('nook.locale'), 'fr');
});
test('throwing storage does not crash', () => {
  const storage = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };
  const i18n = make(storage, 'fr-FR');
  assert.equal(i18n.language(), 'fr');
  assert.doesNotThrow(() => i18n.setLanguage('en'));
});
test('translate falls back to the fallback language text', () => {
  const i18n = make(fakeStorage('fr'), 'fr');
  assert.equal(i18n.translate('tour.next'), 'Suivant');
  assert.equal(i18n.translate('tour.only_en'), 'Only English');
});
