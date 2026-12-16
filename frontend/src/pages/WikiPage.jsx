import { Link } from 'react-router-dom';
import { usePageTitle } from '../hooks/usePageTitle';

export default function WikiPage() {
  usePageTitle('Wiki');

  return (
    <section className="space-y-4">
      <span className="inline-block rounded-full bg-line px-3 py-1 text-xs font-semibold uppercase tracking-wide text-ink">
        Wiki
      </span>
      <h1>Steganography Wiki</h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for steganography techniques, file format internals, and forensic guides.
      </p>
      <div className="pt-2">
        <Link
          to="/wiki/lsb-steganography"
          className="text-sm font-medium text-crimson underline underline-offset-4 hover:text-maroon"
        >
          Open sample wiki article (/wiki/lsb-steganography)
        </Link>
      </div>
    </section>
  );
}
