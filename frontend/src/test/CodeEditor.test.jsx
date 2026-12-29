import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CodeEditor from "../components/CodeEditor";

function ControlledEditor({ initialCode = "", ...props }) {
  const [code, setCode] = useState(initialCode);
  return <CodeEditor value={code} onChange={setCode} {...props} />;
}

describe("CodeEditor", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders line-number gutter, language badge, and updates code on input", () => {
    render(
      <ControlledEditor
        initialCode={"def solve():\n    return 1"}
        language="python"
        starterCode="def solve():\n    pass"
        sampleTestCases={[{ input: "1 2", expected_output: "3" }]}
        hiddenTestCount={2}
      />
    );

    expect(screen.getByTestId("code-language-badge")).toHaveTextContent("python");
    expect(screen.getByText(/1 sample • 2 hidden/i)).toBeInTheDocument();
    const textarea = screen.getByLabelText(/code editor/i);
    expect(textarea).toHaveValue("def solve():\n    return 1");

    fireEvent.change(textarea, { target: { value: "print(1)\nprint(2)" } });
    expect(textarea).toHaveValue("print(1)\nprint(2)");
  });

  it("inserts 4 spaces on Tab key press and resets to starter code", () => {
    render(
      <ControlledEditor
        initialCode="def solve():"
        starterCode={"def solve():\n    pass"}
        language="python"
      />
    );

    const textarea = screen.getByLabelText(/code editor/i);
    textarea.selectionStart = textarea.value.length;
    textarea.selectionEnd = textarea.value.length;

    const tabEvt = fireEvent.keyDown(textarea, { key: "Tab" });
    expect(tabEvt).toBe(false); // preventDefault was called
    expect(textarea).toHaveValue("def solve():    ");

    fireEvent.click(screen.getByRole("button", { name: /reset starter code/i }));
    expect(textarea).toHaveValue("def solve():\n    pass");
  });

  it("runs sample tests and displays PASSED, FAILED, TIMEOUT, ERROR statuses and stderr", async () => {
    const onRunTests = vi.fn().mockResolvedValue({
      backend: "local_sandbox",
      passed: 1,
      total: 4,
      results: [
        {
          index: 0,
          passed: true,
          status: "PASSED",
          runtime_ms: 12.4,
          stdout: "3\n",
          stderr: "",
          expected_output: "3\n",
        },
        {
          index: 1,
          passed: false,
          status: "FAILED",
          runtime_ms: 10.1,
          stdout: "99\n",
          stderr: "",
          expected_output: "42\n",
        },
        {
          index: 2,
          passed: false,
          status: "TIMEOUT",
          runtime_ms: 3001.0,
          stdout: "",
          stderr: "Execution timed out after 3s",
          expected_output: "5",
        },
        {
          index: 3,
          passed: false,
          status: "ERROR",
          runtime_ms: 8.2,
          stdout: "",
          stderr: "SyntaxError: invalid syntax",
          expected_output: "7",
        },
      ],
    });

    render(
      <ControlledEditor
        initialCode="print(3)"
        language="python"
        starterCode=""
        onRunTests={onRunTests}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /run sample tests/i }));

    await waitFor(() => {
      expect(onRunTests).toHaveBeenCalledWith("print(3)", "python");
    });

    expect(await screen.findByText(/passed 1 \/ 4 sample tests/i)).toBeInTheDocument();
    expect(screen.getByText("local_sandbox")).toBeInTheDocument();
    expect(screen.getByText("PASSED")).toBeInTheDocument();
    expect(screen.getByText("FAILED")).toBeInTheDocument();
    expect(screen.getByText("TIMEOUT")).toBeInTheDocument();
    expect(screen.getByText("ERROR")).toBeInTheDocument();
    expect(screen.getByText("12.4 ms")).toBeInTheDocument();
    expect(screen.getByText(/SyntaxError: invalid syntax/i)).toBeInTheDocument();
  });

  it("displays error banner when sample test execution fails", async () => {
    const onRunTests = vi.fn().mockRejectedValue(new Error("Code runner unavailable"));

    render(
      <ControlledEditor
        initialCode="print(1)"
        language="python"
        onRunTests={onRunTests}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /run sample tests/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/code runner unavailable/i);
  });
});
