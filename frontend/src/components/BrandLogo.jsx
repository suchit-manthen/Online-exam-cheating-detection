import { Link } from "react-router-dom";

export function BrandEmblem({ size = 30 }) {
  return (
    <svg
      className="se-emblem"
      width={size}
      height={size}
      viewBox="0 0 32 32"
      aria-hidden="true"
    >
      <rect x="0.5" y="0.5" width="31" height="31" rx="8" fill="#0b1120" stroke="#1e293b" />
      <path
        d="M16 6.5 24 9.5v6.2c0 4.9-3.3 8.6-8 9.8-4.7-1.2-8-4.9-8-9.8V9.5l8-3Z"
        fill="none"
        stroke="#f8fafc"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path
        d="m12.4 16.2 2.5 2.5 4.9-5.1"
        fill="none"
        stroke="#60a5fa"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export default function BrandLogo({ to = "/", sectionLabel = "", subtitle = "", onClick }) {
  const content = (
    <>
      <BrandEmblem size={30} />
      <span className="brand-wordmark-wrap">
        <span className="brand-wordmark">SecureExam</span>
        {subtitle && <span className="brand-subtitle mono">{subtitle}</span>}
      </span>
      {sectionLabel && <span className="brand-tag">{sectionLabel}</span>}
    </>
  );

  if (!to) {
    return <div className="brand-link">{content}</div>;
  }

  return (
    <Link to={to} className="brand-link" onClick={onClick}>
      {content}
    </Link>
  );
}
