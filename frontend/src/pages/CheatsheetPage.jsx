import { usePageTitle } from '../hooks/usePageTitle';

export default function CheatsheetPage() {
  usePageTitle('Cheatsheet');

  return (
    <section className="space-y-4">
      <span className="inline-block rounded-full bg-line px-3 py-1 text-xs font-semibold uppercase tracking-wide text-ink">
        Cheatsheet
      </span>
      <h1>CTF Steganalysis Cheatsheet</h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for quick-reference commands, magic bytes, and common steganography checklists.
      </p>
    </section>
  );
}
