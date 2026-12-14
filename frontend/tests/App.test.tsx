import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "../src/App";

describe("App", () => {
  it("renders the Milestone 0 prototype status", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "CareOps AI" })).toBeInTheDocument();
    expect(screen.getByTestId("milestone-status")).toHaveTextContent("Milestone 0 skeleton ready.");
  });
});
