import { Link } from 'react-router-dom';
import { usePageTitle } from '../hooks/usePageTitle';
import { ROUTES } from '../lib/routes';

export default function NotFoundPage() {
  usePageTitle('404 Not Found');

  return (
    <section className="space-y-4 py-12 text-center">
      <p className="text-sm font-semibold uppercase tracking-widest text-crimson">404</p>
      <h1>Page Not Found</h1>
      <p className="mx-auto max-w-md text-ink-muted">
        Nothing was found at this path. Return to the upload page to start a new analysis.
      </p>
      <div className="pt-2">
        <Link
          to={ROUTES.UPLOAD}
          className="btn btn-primary"
        >
          Back to Upload
        </Link>
      </div>
    </section>
  );
}
