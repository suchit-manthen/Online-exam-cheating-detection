const STATUS_META = {
  COMPLETED: { label: "Completed", cls: "badge--completed" },
  ONGOING: { label: "Ongoing", cls: "badge--ongoing" },
  FLAGGED: { label: "Flagged", cls: "badge--flagged" },
  TERMINATED: { label: "Terminated", cls: "badge--terminated" },
  ACTIVE: { label: "Active", cls: "badge--completed" },
  ARCHIVED: { label: "Archived", cls: "badge--neutral" },
  INACTIVE: { label: "Archived", cls: "badge--neutral" },
};

export default function StatusBadge({ status }) {
  const meta = STATUS_META[status] || { label: status || "Unknown", cls: "badge--neutral" };
  return <span className={`badge ${meta.cls}`}>{meta.label}</span>;
}
