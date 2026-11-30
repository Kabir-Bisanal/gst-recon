// Runs the Python engine (gstrecon) inside Pyodide, off the main thread.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
importScripts(PYODIDE + "pyodide.js");

const progress = (text) => postMessage({ type: "progress", text });

const ready = (async () => {
  progress("Loading Python in your browser (about 10 MB, first time only)…");
  const py = await loadPyodide({ indexURL: PYODIDE });
  progress("Loading the reconciliation engine…");
  const files = await (await fetch("py-files.json")).json();
  await Promise.all(files.map(async (rel) => {
    const res = await fetch("py/" + rel);
    if (!res.ok) throw new Error(`could not load ${rel} (${res.status})`);
    const dir = "/home/pyodide/" + rel.split("/").slice(0, -1).join("/");
    py.FS.mkdirTree(dir);
    py.FS.writeFile("/home/pyodide/" + rel, await res.text());
  }));
  py.runPython("import sys; sys.path.insert(0, '/home/pyodide'); import gstrecon.web as W");
  return py;
})();

onmessage = async ({ data }) => {
  const { id, cmd, args = {} } = data;
  try {
    const py = await ready;
    const W = py.globals.get("W");
    let out;
    if (cmd === "warm") out = "{}";
    else if (cmd === "demo") out = W.run_demo(args.seed, args.difficulty);
    else if (cmd === "samples") out = W.sample_files();
    else if (cmd === "files") {
      const list = py.toPy(args.twob);
      const names = py.toPy(args.names || []);
      out = W.run_files(args.register, list, names);
      list.destroy();
      names.destroy();
    } else throw new Error("unknown command " + cmd);
    W.destroy();
    postMessage({ type: "result", id, ok: true, json: out });
  } catch (err) {
    postMessage({ type: "result", id, ok: false, error: String(err && err.message || err) });
  }
};
