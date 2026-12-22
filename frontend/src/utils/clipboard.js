export const blockClipboard = (logEvent) => {
  const handleCopy = (e) => {
    e.preventDefault();
    logEvent("COPY_ATTEMPT");
  };

  const handlePaste = (e) => {
    e.preventDefault();
    logEvent("PASTE_ATTEMPT");
  };

  document.addEventListener("copy", handleCopy);
  document.addEventListener("paste", handlePaste);

  return () => {
    document.removeEventListener("copy", handleCopy);
    document.removeEventListener("paste", handlePaste);
  };
};
  