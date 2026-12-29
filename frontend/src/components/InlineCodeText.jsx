export default function InlineCodeText({ text }) {
  const raw = String(text ?? "");
  if (!raw.includes("`")) return raw;

  const parts = raw.split(/(`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.length >= 2 && part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={idx} className="inline-code mono">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}
