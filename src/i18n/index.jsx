import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore } from 'react';
import { Segmented } from '../components/Segmented.jsx';

export { createI18n } from './core.js';

const I18nContext = createContext(null);

export function I18nProvider({ i18n, children }) {
  return <I18nContext.Provider value={i18n}>{children}</I18nContext.Provider>;
}

/** { t(key, params?), locale, setLocale(lang), locales } */
export function useT() {
  const i18n = useContext(I18nContext);
  if (!i18n) throw new Error('useT must be used inside <I18nProvider i18n={createI18n(...)}>');
  const subscribe = useCallback((fn) => i18n.subscribe(fn), [i18n]);
  const locale = useSyncExternalStore(subscribe, () => i18n.language());
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);
  return useMemo(
    () => ({
      t: (key, params) => i18n.translate(key, params),
      locale,
      setLocale: (lang) => i18n.setLanguage(lang),
      locales: i18n.locales ?? [],
    }),
    [i18n, locale],
  );
}

export function LocaleSwitch(props) {
  const { locale, setLocale, locales } = useT();
  return (
    <Segmented
      label="Language"
      {...props}
      value={locale}
      onChange={setLocale}
      options={locales.map((l) => ({ value: l, label: l.toUpperCase() }))}
    />
  );
}
