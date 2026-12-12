import english from './en.js';

const STORAGE_KEY = 'detection-ui-language';
const LANGUAGES = ['en', 'zh-CN'];

function savedLanguage() {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    if (LANGUAGES.includes(value)) return value;
  } catch {
    // The default also works when storage is disabled.
  }
  return 'en';
}

let language = savedLanguage();

export function getLanguage() {
  return language;
}

function translate(targetLanguage, message, values = []) {
  const source = String(message ?? '');
  let translated = targetLanguage === 'en' && Object.hasOwn(english, source) ? english[source] : source;
  if (targetLanguage === 'en' && source === '{0} 张' && Number(values[0]) === 1) translated = '{0} image';
  return values.length ? translated.replace(/\{(\d+)\}/g, (_, index) => String(values[index] ?? '')) : translated;
}

export function t(message, ...values) {
  return translate(language, message, values);
}

export function localizedSampleCode(code) {
  const number = String(code ?? '').match(/^(?:Sample|样本) #(\d+)$/)?.[1];
  return number ? t('样本 #{0}', number) : code;
}

function updateMarkup(previous = 'en') {
  document.documentElement.lang = language;
  for (const element of document.querySelectorAll('[data-i18n]')) {
    const key = element.dataset.i18n;
    if (element.textContent.trim() === translate(previous, key)) element.textContent = t(key);
  }
  for (const name of ['title', 'aria-label', 'alt', 'placeholder']) {
    const marker = 'data-i18n-' + name;
    for (const element of document.querySelectorAll('[' + marker + ']')) {
      const key = element.getAttribute(marker);
      if (element.getAttribute(name) === translate(previous, key)) element.setAttribute(name, t(key));
    }
  }
}

export function initLanguageSwitcher(onChange) {
  const trigger = document.getElementById('language-toggle');
  const panel = document.getElementById('language-options');
  const choices = [...panel.querySelectorAll('[data-language]')];

  function updateChoices() {
    for (const choice of choices) choice.setAttribute('aria-pressed', String(choice.dataset.language === language));
  }

  function toggle(open, restoreFocus = false) {
    panel.hidden = !open;
    trigger.setAttribute('aria-expanded', String(open));
    if (open) choices.find((choice) => choice.dataset.language === language).focus();
    else if (restoreFocus) trigger.focus();
  }

  updateMarkup();
  updateChoices();
  trigger.addEventListener('click', () => toggle(panel.hidden));
  panel.addEventListener('click', (event) => {
    const next = event.target.closest('[data-language]')?.dataset.language;
    if (!LANGUAGES.includes(next)) return;
    toggle(false, true);
    if (next === language) return;
    const previous = language;
    language = next;
    try {
      localStorage.setItem(STORAGE_KEY, language);
    } catch {
      // Keep the selection for the current page even when it cannot be saved.
    }
    updateMarkup(previous);
    updateChoices();
    onChange();
  });
  document.addEventListener('keydown', (event) => {
    if (!panel.hidden && event.key === 'Escape') {
      event.stopPropagation();
      toggle(false, true);
    }
  }, true);
  document.addEventListener('click', (event) => {
    if (!panel.hidden && !trigger.parentElement.contains(event.target)) toggle(false);
  });
}
