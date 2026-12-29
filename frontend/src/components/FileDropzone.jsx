import { useRef, useState } from "react";

export default function FileDropzone({
  id,
  accept,
  onChange,
  fileName = "",
  fileMeta = "",
  hint = "Click to browse or drag and drop a file",
  onClear,
  disabled = false,
}) {
  const inputRef = useRef(null);
  const [dragging, setDragging] = useState(false);

  const handleDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    if (disabled) return;
    const files = e.dataTransfer?.files;
    if (files && files.length > 0 && onChange) {
      onChange({ target: { files, value: files[0].name } });
    }
  };

  return (
    <div className="file-dropzone-wrap">
      <label
        htmlFor={id}
        className={`file-dropzone ${dragging ? "file-dropzone--drag" : ""} ${
          disabled ? "file-dropzone--disabled" : ""
        }`}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <input
          ref={inputRef}
          id={id}
          type="file"
          accept={accept}
          disabled={disabled}
          className="visually-hidden"
          onChange={onChange}
        />
        <span className="file-dropzone__icon" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path
              d="M12 16V4m0 0-4 4m4-4 4 4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
        <span className="file-dropzone__body">
          <strong className="file-dropzone__cta">
            {fileName ? "Replace selected file" : "Choose a file"}
          </strong>
          <span className="file-dropzone__hint">{hint}</span>
        </span>
      </label>

      {fileName && (
        <div className="file-dropzone__selected">
          <span className="mono file-dropzone__name">
            {fileName}
            {fileMeta ? ` (${fileMeta})` : ""}
          </span>
          {onClear && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={() => {
                if (inputRef.current) inputRef.current.value = "";
                onClear();
              }}
            >
              Remove file
            </button>
          )}
        </div>
      )}
    </div>
  );
}
