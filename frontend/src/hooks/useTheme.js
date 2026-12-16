import { useState } from 'react';

// Keep in sync with the inline script in index.html.
const STORAGE_KEY = 'tartarus-theme';

export function useTheme() {
  // The script in index.html has already set the class by the time React starts.
  const [isDark, setIsDark] = useState(() =>
    document.documentElement.classList.contains('dark')
  );

  function toggleTheme() {
    const nextIsDark = !isDark;
    document.documentElement.classList.toggle('dark', nextIsDark);
    setIsDark(nextIsDark);

    try {
      localStorage.setItem(STORAGE_KEY, nextIsDark ? 'dark' : 'light');
    } catch {
      // Storage is blocked: the theme still changes, but only until reload.
    }
  }

  return { isDark, toggleTheme };
}
