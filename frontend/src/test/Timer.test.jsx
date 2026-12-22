import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Timer from "../components/Timer";

describe("Timer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("formats MM:SS and applies warning/critical classes", () => {
    const { container, rerender } = render(<Timer durationSeconds={600} />);
    expect(screen.getByRole("timer")).toHaveTextContent("10:00");
    expect(container.querySelector(".timer-chip")).toBeTruthy();

    rerender(<Timer durationSeconds={200} key="warn" />);
    expect(container.querySelector(".timer-chip--warning")).toBeTruthy();

    rerender(<Timer durationSeconds={45} key="crit" />);
    expect(container.querySelector(".timer-chip--critical")).toBeTruthy();
  });

  it("calls onExpire exactly once at 00:00", () => {
    const onExpire = vi.fn();
    render(<Timer durationSeconds={2} onExpire={onExpire} />);

    act(() => {
      vi.advanceTimersByTime(5000);
    });

    expect(screen.getByRole("timer")).toHaveTextContent("00:00");
    expect(onExpire).toHaveBeenCalledTimes(1);
  });
});
