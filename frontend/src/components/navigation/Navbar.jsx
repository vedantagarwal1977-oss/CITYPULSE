import { LogOut, Menu, Plus, User as UserIcon, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useSession } from "../../lib/session";
import { Badge, Button, cx } from "../ui";
import { NAV_SECTIONS } from "./links";

export default function Navbar() {
  const { user, logout, meta } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const [drawer, setDrawer] = useState({ open: false, path: location.pathname });
  const drawerOpen = drawer.open && drawer.path === location.pathname;
  const setDrawerOpen = (open) => setDrawer({ open, path: location.pathname });
  const drawerRef = useRef(null);

  useEffect(() => {
    document.body.style.overflow = drawerOpen ? "hidden" : "";
    return () => {
      document.body.style.overflow = "";
    };
  }, [drawerOpen]);

  const handleLogout = () => {
    logout();
    navigate("/");
  };

  const navItem = (link) => (
    <NavLink
      key={link.to}
      to={link.to}
      end={link.to === "/"}
      className={({ isActive }) =>
        cx(
          "group flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] font-semibold transition",
          isActive
            ? "bg-white text-[var(--color-ink)] shadow-sm"
            : "text-slate-300 hover:bg-white/8 hover:text-white",
        )
      }
    >
      {({ isActive }) => (
        <>
          <span
            className={cx(
              "flex h-7 w-7 items-center justify-center rounded-md",
              isActive ? "bg-[var(--color-teal)] text-white" : "text-slate-400 group-hover:text-white",
            )}
          >
            <link.icon size={15} />
          </span>
          {link.label}
        </>
      )}
    </NavLink>
  );

  return (
    <>
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[248px] flex-col border-r border-white/10 bg-[var(--color-ink)] px-4 py-5 lg:flex">
        <Link to="/" className="flex items-center gap-3 px-2">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg border border-white/15 bg-white/10 text-white">
            <span className="h-4 w-4 rounded-full border-[3px] border-teal-300" />
          </span>
          <span>
            <span className="block text-[15px] font-bold tracking-tight text-white">CityPulse</span>
            <span className="block text-[9px] font-bold uppercase tracking-[0.16em] text-slate-400">Delhi civic operations</span>
          </span>
        </Link>

        <nav className="mt-7 flex-1 overflow-y-auto pr-1">
          {NAV_SECTIONS.map((section) => (
            <div key={section.title} className="mb-5">
              <p className="mb-2 px-3 text-[9px] font-bold uppercase tracking-[0.16em] text-slate-500">{section.title}</p>
              <div className="space-y-1">{section.links.map(navItem)}</div>
            </div>
          ))}
        </nav>

        <div className="border-t border-white/10 pt-4">
          {user ? (
            <Link
              to="/profile"
              className="flex items-center gap-3 rounded-lg px-2 py-2 text-white transition hover:bg-white/8"
            >
              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-teal-600 text-xs font-bold">
                {(user.name || "C").slice(0, 1).toUpperCase()}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs font-bold">{user.name}</span>
                <span className="block text-[10px] text-slate-400">{user.credits ?? 0} credits</span>
              </span>
              <UserIcon size={15} className="text-slate-400" />
            </Link>
          ) : (
            <Link to="/login" className="block">
              <Button className="w-full" size="sm">
                Sign in
              </Button>
            </Link>
          )}
        </div>
      </aside>

      <header className="sticky top-0 z-30 border-b border-[var(--color-border)] bg-white/95 px-4 backdrop-blur lg:hidden">
        <div className="flex h-14 items-center">
          <Link to="/" className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--color-ink)]">
              <span className="h-3.5 w-3.5 rounded-full border-[2px] border-teal-300" />
            </span>
            <span className="text-sm font-bold text-[var(--color-ink)]">CityPulse</span>
          </Link>
          <div className="ml-auto flex items-center gap-1.5">
            {meta?.live_data_enabled && (
              <Badge tone="low" className="hidden xs:inline-flex">live data</Badge>
            )}
            <Link to="/report" aria-label="Report an issue">
              <Button size="sm" className="h-9 px-2.5">
                <Plus size={15} />
              </Button>
            </Link>
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className="rounded-lg p-2 text-[var(--color-text-secondary)]"
              aria-label="Open navigation"
            >
              <Menu size={20} />
            </button>
          </div>
        </div>
      </header>

      {drawerOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="absolute inset-0 bg-slate-950/45" onClick={() => setDrawerOpen(false)} />
          <div ref={drawerRef} className="absolute right-0 top-0 h-full w-[88%] max-w-sm overflow-y-auto bg-[var(--color-ink)] p-5 text-white">
            <div className="mb-5 flex items-center justify-between">
              <span className="text-sm font-bold">Navigation</span>
              <button type="button" onClick={() => setDrawerOpen(false)} className="rounded-lg p-1.5 text-slate-300" aria-label="Close navigation">
                <X size={18} />
              </button>
            </div>
            {NAV_SECTIONS.map((section) => (
              <div key={section.title} className="mb-5">
                <p className="mb-2 px-3 text-[9px] font-bold uppercase tracking-[0.16em] text-slate-500">{section.title}</p>
                <div className="space-y-1">{section.links.map((link) => navItem(link))}</div>
              </div>
            ))}
            {user && (
              <button type="button" onClick={handleLogout} className="mt-3 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold text-slate-300 hover:bg-white/8">
                <LogOut size={16} /> Sign out
              </button>
            )}
          </div>
        </div>
      )}
    </>
  );
}
