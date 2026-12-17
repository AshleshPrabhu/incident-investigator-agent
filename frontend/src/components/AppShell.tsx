import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  Beaker,
  FileText,
  GitBranch,
  LayoutDashboard,
  Search,
  Shield,
  SlidersHorizontal,
  Video,
  Wifi,
} from "lucide-react";

export function AppShell({
  children,
  onVideo,
}: {
  children: ReactNode;
  onVideo: () => void;
}) {
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">
            <Search size={18} strokeWidth={3} />
          </span>
          <span>
            INCIDENT<span className="brand-accent">FORGE</span>
          </span>
        </div>
        <nav className="nav-list">
          <NavLink to="/" end className="nav-item">
            <LayoutDashboard size={16} />
            <span>Dashboard</span>
          </NavLink>
          <NavLink to="/scenario" className="nav-item">
            <SlidersHorizontal size={16} />
            <span>Scenario Builder</span>
          </NavLink>
          <NavLink to="/investigation" className="nav-item">
            <Wifi size={16} />
            <span>Live Investigation</span>
            <b className="live-pill">LIVE</b>
          </NavLink>
          <NavLink to="/results" className="nav-item">
            <FileText size={16} />
            <span>Results</span>
          </NavLink>
          <NavLink to="/benchmarks" className="nav-item">
            <Beaker size={16} />
            <span>Benchmark Lab</span>
          </NavLink>
          <NavLink to="/workflow" className="nav-item">
            <GitBranch size={16} />
            <span>Workflow Explorer</span>
          </NavLink>
        </nav>
        <button className="video-link" onClick={onVideo}>
          <Video size={15} /> Watch recorded demo
        </button>
        <div className="sandbox-card">
          <span className="shield-icon">
            <Shield size={18} />
          </span>
          <h3>SANDBOX MODE</h3>
          <p>
            Every run is isolated.
            <br />
            Your real services and files are never touched.
          </p>
        </div>
        <div className="sidebar-foot">● Made for safe agent testing</div>
      </aside>
      <main className="main-shell">{children}</main>
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  children,
}: {
  eyebrow: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
      </div>
      <div className="header-actions">{children}</div>
    </header>
  );
}
export function Button({
  children,
  dark = false,
  yellow = false,
  onClick,
  disabled = false,
  className = "",
}: {
  children: ReactNode;
  dark?: boolean;
  yellow?: boolean;
  onClick?: () => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <button
      disabled={disabled}
      onClick={onClick}
      className={`btn ${dark ? "dark" : ""} ${yellow ? "yellow" : ""} ${className}`}
    >
      {children}
    </button>
  );
}
export function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="mini-stat">
      <small>{label}</small>
      <strong>{value}</strong>
    </div>
  );
}
