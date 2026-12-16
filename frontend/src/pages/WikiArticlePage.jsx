import { Link, useParams } from 'react-router-dom';
import { usePageTitle } from '../hooks/usePageTitle';
import { ROUTES } from '../lib/routes';

export default function WikiArticlePage() {
  const { slug } = useParams();
  usePageTitle(`Wiki: ${slug}`);

  return (
    <section className="space-y-4">
      <Link
        to={ROUTES.WIKI}
        className="text-sm font-medium text-ink-muted hover:text-ink"
      >
        &larr; Back to Wiki
      </Link>
      <h1>
        Wiki Article: <code className="rounded bg-line px-2 py-0.5 text-2xl">{slug}</code>
      </h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for rendered markdown content of the wiki entry{' '}
        <span className="font-mono font-medium text-ink">{slug}</span>.
      </p>
    </section>
  );
}
