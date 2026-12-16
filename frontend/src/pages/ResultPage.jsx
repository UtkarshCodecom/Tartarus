import { useParams } from 'react-router-dom';
import { usePageTitle } from '../hooks/usePageTitle';

export default function ResultPage() {
  const { id } = useParams();
  usePageTitle(`Result ${id}`);

  return (
    <section className="space-y-4">
      <span className="inline-block rounded-full bg-line px-3 py-1 text-xs font-semibold uppercase tracking-wide text-ink">
        Analysis Result
      </span>
      <h1>
        Result <code className="rounded bg-line px-2 py-0.5 text-2xl">{id}</code>
      </h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for steganalysis tool cards, bit-plane grids, hex inspection, and extracted
        downloads for analysis ID <span className="font-mono font-medium text-ink">{id}</span>.
      </p>
    </section>
  );
}
