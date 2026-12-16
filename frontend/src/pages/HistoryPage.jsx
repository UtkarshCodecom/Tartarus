import { usePageTitle } from '../hooks/usePageTitle';

export default function HistoryPage() {
  usePageTitle('History');

  return (
    <section className="space-y-4">
      <span className="inline-block rounded-full bg-line px-3 py-1 text-xs font-semibold uppercase tracking-wide text-ink">
        History
      </span>
      <h1>Analysis History</h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for previously run image analyses and quick links back to saved results.
      </p>
    </section>
  );
}
