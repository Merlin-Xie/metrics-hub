"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

const NAV = [
  { href: "/dashboard", label: "总览", icon: "M3 12l9-9 9 9M5 10v10h14V10" },
  {
    href: "/receivers",
    label: "数据源",
    icon: "M4 7h16M4 12h16M4 17h10",
  },
  {
    href: "/metrics",
    label: "指标",
    icon: "M4 19V5m0 14h16M8 15l3-4 3 2 4-6",
  },
  {
    href: "/series",
    label: "序列",
    icon: "M4 6h16M4 12h16M4 18h16",
  },
  {
    href: "/events",
    label: "事件",
    icon: "M12 8v4l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z",
  },
  {
    href: "/settings",
    label: "设置",
    icon: "M12 15a3 3 0 100-6 3 3 0 000 6zm8-3a8 8 0 01-.2 1.8l2 1.6-2 3.4-2.4-.9a8 8 0 01-3.1 1.8L14 22h-4l-.3-2.3a8 8 0 01-3.1-1.8l-2.4.9-2-3.4 2-1.6A8 8 0 014 12a8 8 0 01.2-1.8l-2-1.6 2-3.4 2.4.9A8 8 0 019.7 4.3L10 2h4l.3 2.3a8 8 0 013.1 1.8l2.4-.9 2 3.4-2 1.6A8 8 0 0120 12z",
  },
];

function NavIcon({ path }: { path: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={path} />
    </svg>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  return (
    <div className="shell">
      <button className="mobile-toggle" type="button" onClick={() => setOpen((value) => !value)} aria-label="切换导航">
        <span />
        <span />
        <span />
      </button>
      <aside className={`sidebar ${open ? "sidebar-open" : ""}`}>
        <Link href="/dashboard" className="brand" onClick={() => setOpen(false)}>
          <span className="brand-mark">M</span>
          <span>
            <strong>Metrics Hub</strong>
            <small>power by Merlin, Windvane, Flint</small>
          </span>
        </Link>
        <nav>
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={active ? "nav-item nav-active" : "nav-item"}
                onClick={() => setOpen(false)}
              >
                <NavIcon path={item.icon} />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          <span className="dot dot-good" />
          <div>
            <strong>平台运行中</strong>
            <small>管理面</small>
          </div>
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="topbar-title">运行指标接入平台</span>
          <span className="topbar-meta">push · pull · probe</span>
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}
