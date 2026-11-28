import { useEffect, type ReactNode } from "react";
import type { JobStatus, VersionStatus } from "../api/types";

const VSTATUS: Record<VersionStatus, [string, string]> = {
  ACTIVE: ["운영", "b-active"],
  CANDIDATE: ["대기", "b-candidate"],
  REJECTED: ["탈락", "b-rejected"],
  ARCHIVED: ["보관", "b-archived"],
};
export function VersionBadge({ status }: { status: VersionStatus }) {
  const [t, c] = VSTATUS[status];
  return <span className={`badge ${c}`}>{t}</span>;
}

export const JOB_STATUS: Record<JobStatus, [string, string]> = {
  QUEUED: ["대기", "b-candidate"],
  RUNNING: ["실행 중", "b-run"],
  EVALUATED: ["평가 완료", "b-pass"],
  PASSED: ["판정 완료", "b-active"],
  FAILED: ["실패", "b-rejected"],
};
export function JobBadge({ status }: { status: JobStatus }) {
  const [t, c] = JOB_STATUS[status];
  return <span className={`badge ${c}`}>{t}</span>;
}

export function Modal({ title, children, onClose, wide }: { title: string; children: ReactNode; onClose(): void; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div className={`modal${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof Error ? error.message : String(error);
  return <div className="error" role="alert">{msg}</div>;
}

export const dateTime = (iso: string) => {
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
};
export const jobName = (id: number) => `J-${String(id).padStart(4, "0")}`;
