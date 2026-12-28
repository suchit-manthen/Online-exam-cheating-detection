import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Timer from "../components/Timer";

describe("Timer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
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

  it("calls onExpire exactly once at 00:00 without React render warnings", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const onExpire = vi.fn();
    render(<Timer durationSeconds={2} onExpire={onExpire} />);

    act(() => {
      vi.advanceTimersByTime(5000);
    });

    expect(screen.getByRole("timer")).toHaveTextContent("00:00");
    expect(onExpire).toHaveBeenCalledTimes(1);
    expect(errorSpy).not.toHaveBeenCalled();
  });

  it("syncs with expiresAt wall-clock deadline across time jumps and visibilitychange", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const base = new Date("2026-12-28T10:00:00.000Z").getTime();
    vi.setSystemTime(base);
    const expiresAt = new Date(base + 120_000).toISOString(); // 2 minutes
    const onExpire = vi.fn();

    render(<Timer expiresAt={expiresAt} onExpire={onExpire} />);
    expect(screen.getByRole("timer")).toHaveTextContent("02:00");

    // Simulate background tab throttling: wall-clock jumps forward 75 seconds
    act(() => {
      vi.setSystemTime(base + 75_000);
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(screen.getByRole("timer")).toHaveTextContent("00:45");
    expect(onExpire).not.toHaveBeenCalled();

    // Jump past deadline and trigger visibilitychange + extra ticks
    act(() => {
      vi.setSystemTime(base + 130_000);
      document.dispatchEvent(new Event("visibilitychange"));
      vi.advanceTimersByTime(3000);
    });
    expect(screen.getByRole("timer")).toHaveTextContent("00:00");
    expect(onExpire).toHaveBeenCalledTimes(1);
    expect(errorSpy).not.toHaveBeenCalled();
  });
});
