// Adds matchers such as toBeInTheDocument, and unmounts every rendered page after its test.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);
