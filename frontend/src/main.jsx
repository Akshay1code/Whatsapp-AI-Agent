import { createRoot } from "react-dom/client";
import Root from "./Root";

document.body.classList.toggle(
  "conceal",
  localStorage.getItem("conceal") === "yes",
);
createRoot(document.getElementById("root")).render(<Root />);
