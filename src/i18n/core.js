import { TranslationStore } from 'transvision-core';

/**
 * Build a transvision-core store for an app.
 * messages: { [lang]: { [namespace]: { key: 'text' } } }
 * Start language: saved choice, then the browser language, then `fallback`.
 */
export function createI18n({
  messages,
  languages,
  fallback,
  storageKey = 'nook.locale',
  storage = globalThis.localStorage,
  navigatorLanguage = globalThis.navigator?.language,
}) {
  const read = () => {
    try {
      return storage?.getItem(storageKey) ?? null;
    } catch {
      return null;
    }
  };
  const write = (value) => {
    try {
      storage?.setItem(storageKey, value);
    } catch {
      /* private mode: the choice just isn't remembered */
    }
  };

  const saved = read();
  const browser = String(navigatorLanguage || '').toLowerCase().split('-')[0];
  const start = [saved, browser].find((l) => l && languages.includes(l)) ?? fallback;

  const store = new TranslationStore({
    defaultLanguage: start,
    fallbackLanguage: fallback,
    availableLanguages: languages,
    missingKeyStrategy: 'raw-key',
  });
  for (const [lang, namespaces] of Object.entries(messages || {})) {
    for (const [ns, data] of Object.entries(namespaces)) store.merge(lang, ns, data);
  }
  store.locales = [...languages];
  store.subscribe(() => write(store.language()));
  return store;
}
