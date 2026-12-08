import { useEffect, useMemo, useState } from "react";
import { Clock } from "lucide-react";
import { formatDurationMs, formatRelative } from "../../lib/hooks";
import type { Job } from "../../lib/types";
import { Badge } from "../ui";
import { isTerminal, statusLabel } from "./types";

function LiveElapsed({ startIso }: { startIso: string | null | undefined }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, []);
  const ms = startIso ? Math.max(0, now - new Date(startIso).getTime()) : 0;
  return <span>{formatDurationMs(ms)}</span>;
}

export default function JobRow({
  job,
  onCancel,
  onRetry,
  onResume,
}: {
  job: Job;
  onCancel: (id: string) => void;
  onRetry: (id: string) => void;
  onResume?: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const done = isTerminal(job.status);

  const finalElapsedMs = useMemo(() => {
    if (!done) return null;
    if (job.duration_ms != null) return job.duration_ms;
    if (job.finished_at && (job.started_at || job.created_at)) {
      return Math.max(
        0,
        new Date(job.finished_at).getTime() - new Date(job.started_at || job.created_at).getTime(),
      );
    }
    return null;
  }, [done, job.duration_ms, job.finished_at, job.started_at, job.created_at]);

  const attempts = (job.attempts ?? []).slice(-4).reverse();

  return (
    <div className="job-card">
      <div className="job-card-head">
        <span className={`job-dot ${job.status}`} />
        <span
          className="job-model"
          title={`${job.channel_name ? `${job.channel_name} · ` : ""}${job.model_name}`}
        >
          {job.channel_name && <span className="job-channel-badge">{job.channel_name}</span>}
          {job.model_name}
        </span>
        <Badge
          tone={
            job.status === "succeeded"
              ? "ok"
              : job.status === "failed" || job.status === "uncertain"
                ? "error"
                : "accent"
          }
        >
          {statusLabel(job.status)}
        </Badge>
        {!done ? (
          <span className="job-timer-badge running mono" title="生成中，实时耗时">
            <Clock size={11} className="spin-slow" />
            <LiveElapsed startIso={job.started_at || job.created_at} />
          </span>
        ) : finalElapsedMs != null ? (
          <span className="job-timer-badge done mono" title="生成总耗时">
            <span>耗时 {formatDurationMs(finalElapsedMs)}</span>
          </span>
        ) : null}
        <span className="job-stage">{job.stage || formatRelative(job.created_at)}</span>
      </div>
      {!done && (
        <div className="job-bar">
          <i style={{ width: `${Math.max(6, Math.min(100, job.progress * 100))}%` }} />
        </div>
      )}
      {job.error && <p className="job-error">{job.error}</p>}
      <div className="job-actions">
        {!done ? (
          <button className="btn btn-ghost btn-sm" onClick={() => onCancel(job.id)}>
            取消
          </button>
        ) : (
          <>
            {job.can_resume && onResume && (
              <button className="btn btn-soft btn-sm" onClick={() => onResume(job.id)}>
                恢复查询
              </button>
            )}
            {(job.status === "failed" || job.status === "uncertain") && (
              <button className="btn btn-soft btn-sm" onClick={() => onRetry(job.id)}>
                {job.status === "uncertain" ? "重新提交" : "重试"}
              </button>
            )}
          </>
        )}
        <button className="btn btn-ghost btn-sm" onClick={() => setOpen((value) => !value)}>
          {open ? "收起" : "详情"}
        </button>
      </div>
      {open && (
        <div className="job-attempts">
          {attempts.length === 0 && <span className="faint">还没有线路记录</span>}
          {attempts.map((attempt, index) => (
            <div className="job-attempt" key={`${attempt.at}-${index}`}>
              <em>{attempt.phase}</em>
              <span>
                {[attempt.channel, attempt.key, attempt.message].filter(Boolean).join(" · ") ||
                  attempt.model ||
                  "—"}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
