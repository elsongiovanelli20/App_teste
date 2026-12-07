import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

// aplica o tema antes do primeiro desenho (evita piscar claro no modo escuro); a CSP não permite script inline no HTML
document.documentElement.dataset.theme = localStorage.getItem("tp_theme") || "auto";

createRoot(document.getElementById("root")!).render(<App />);
