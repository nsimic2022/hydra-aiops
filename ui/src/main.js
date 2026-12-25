// Hydra UI entry: the whole portal page is one Svelte app (ui/src/App.svelte).
import { mount } from "svelte";
import App from "./App.svelte";

const target = document.getElementById("app");
target.replaceChildren();   // "Loading…" text for browsers without JavaScript
mount(App, { target });
