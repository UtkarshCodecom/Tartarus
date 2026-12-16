import { Link, NavLink } from 'react-router-dom';
import { NAV_LINKS, ROUTES } from '../lib/routes';
import ThemeToggle from './ThemeToggle';

export default function Navbar() {
  return (
    <header className="border-b border-line bg-paper-raised">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-4 py-3 sm:px-6">
        <Link
          to={ROUTES.UPLOAD}
          className="flex items-center gap-2 font-display text-lg font-bold tracking-tight text-ink"
        >
          <span className="inline-block h-2.5 w-2.5 rounded-full bg-crimson" aria-hidden="true" />
          <span>TARTARUS</span>
        </Link>

        <nav
          aria-label="Primary"
          className="order-last flex w-full items-center justify-between gap-1 sm:order-none sm:ml-auto sm:w-auto sm:gap-2"
        >
          {NAV_LINKS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                `rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                  isActive
                    ? 'bg-crimson text-paper'
                    : 'text-ink-muted hover:bg-blossom hover:text-ink'
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>

        <ThemeToggle />
      </div>
    </header>
  );
}
