import { Link } from 'react-router-dom';
import { usePageTitle } from '../hooks/usePageTitle';

export default function UploadPage() {
  usePageTitle('Upload');

  return (
    <section className="space-y-4">
      <span className="inline-block rounded-full bg-blossom px-3 py-1 text-xs font-semibold uppercase tracking-wide text-ink">
        Upload
      </span>
      <h1>Analyze an Image for Hidden Data</h1>
      <p className="max-w-2xl text-ink-muted">
        Placeholder for the Tartarus file upload and inspection entry point. Drop an image here once
        the upload workflow is wired up.
      </p>
      <div className="pt-2">
        <Link
          to="/result/demo"
          className="btn btn-secondary"
        >
          Preview Sample Result Route
        </Link>
      </div>
    </section>
  );
}
