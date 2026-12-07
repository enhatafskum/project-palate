// Shared entry point for the manual reserve and scheduled production runs.
async function journalSync({repo,helpers}) {
  const quote = s => "'" + s.replaceAll("'", "'\\''") + "'";
  async function run(...args) {
    let r = await tools.exec_command({cmd:args.map(quote).join(" "),max_output_tokens:30000});
    let output = r.output;
    while (r.session_id && r.exit_code == null) {
      r = await tools.write_stdin({session_id:r.session_id,chars:"",max_output_tokens:30000});
      output += r.output;
    }
    if (r.exit_code !== 0) throw Error(output.slice(-1600));
    return output.trim();
  }
  const owner = await run("python3","-c","import uuid; print(uuid.uuid4())");
  const worker = ["python3", repo+"/scripts/journal.py"];
  const plan = JSON.parse(await run(...worker,"prepare",helpers,owner));
  if (plan.state === "idle" || plan.state === "blocked") return plan;
  if (plan.state !== "prepared") throw Error("Unexpected journal state");
  const source = await run("cat",repo+"/scripts/sync_palate.js");
  const publish = new Function("tools",source+";return syncPalate")(tools);
  const result = await publish({repo,helpers,branch:"main"});
  return JSON.parse(await run(...worker,"finish",helpers,owner,JSON.stringify(result)));
}
