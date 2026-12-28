export const blockClipboard = (logEvent) => {
  const handleCopy = (e) => {
    e.preventDefault();
    logEvent("COPY_ATTEMPT");
  };

  const handleCut = (e) => {
    e.preventDefault();
    logEvent("COPY_ATTEMPT");
  };

  const handlePaste = (e) => {
    e.preventDefault();
    logEvent("PASTE_ATTEMPT");
  };

  const handleContextMenu = (e) => {
    e.preventDefault();
    logEvent("RIGHT_CLICK_ATTEMPT");
  };

  const handleDragStart = (e) => {
    e.preventDefault();
  };

  document.addEventListener("copy", handleCopy);
  document.addEventListener("cut", handleCut);
  document.addEventListener("paste", handlePaste);
  document.addEventListener("contextmenu", handleContextMenu);
  document.addEventListener("dragstart", handleDragStart);

  return () => {
    document.removeEventListener("copy", handleCopy);
    document.removeEventListener("cut", handleCut);
    document.removeEventListener("paste", handlePaste);
    document.removeEventListener("contextmenu", handleContextMenu);
    document.removeEventListener("dragstart", handleDragStart);
  };
};