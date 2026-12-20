// Read-only orchestrator for the weekly PQA. Execute with the connected tools.
// Fetches exact pinned GitHub files; no clone, branch writes, Library writes or
// web search needed. Returns evidence, never automatic overall green.
async function weeklyPQA({helpers, codeRef}) {
  if (!/^[a-f0-9]{40}$/.test(codeRef)) throw Error("Pin the tested control-code commit");
  const repository = "enhatafskum/project-palate";
  const quote = x => "'" + String(x).replaceAll("'", "'\\''") + "'";
  const err = e => String(e).slice(0, 400);
  async function run(cmd) {
    let r = await tools.exec_command({cmd, max_output_tokens: 30000});
    let out = r.output;
    while (r.session_id && r.exit_code == null) {
      r = await tools.write_stdin({session_id:r.session_id, chars:"", max_output_tokens:30000});
      out += r.output;
    }
    if (r.exit_code !== 0) throw Error(out.slice(-1400));
    return out.trim();
  }
  async function read(name, args) {
    const call = tools["mcp__codex_apps__github_" + name];
    if (typeof call !== "function") throw Error("GitHub read tool unavailable: " + name);
    let last;
    for (let i=0; i<2; i++) {
      try {
        const response = await call(args);
        if (response.isError || !response.structuredContent)
          throw Error("GitHub read failed: " + name);
        return response.structuredContent;
      } catch(e) { last=e; }
    }
    throw last;
  }
  const main = async () => {
    const r = await read("fetch_commit",{repo_full_name:repository,commit_sha:"main"});
    const sha=r.commit?.sha;
    if (!/^[a-f0-9]{40}$/.test(sha)) throw Error("Missing main revision");
    return sha;
  };
  const root = await run("mktemp -d");
  const errors = {};
  const files = [
    "scripts/pqa_weekly.py", "scripts/pqa_sources.py", "scripts/pqa_validate.py",
    "scripts/pqa_snapshot.json", "data/lager.csv", "data/smagninger.csv",
    "sweetspot.json", "sandbox/sweetspot.json"
  ];
  let sha, sources, browser, latestDataPR;
  try {
    sha = await main();
    for (const path of files) {
      try {
        const codePaths=["scripts/pqa_weekly.py","scripts/pqa_sources.py","scripts/pqa_validate.py"];
        const f=await read("fetch_file",{repository_full_name:repository,ref:codePaths.includes(path)?codeRef:sha,path,encoding:"base64"});
        const raw=String(f.content).replace(/\s/g,"");
        if (f.encoding!=="base64" || !/^[a-zA-Z0-9+/]*={0,2}$/.test(raw)
            || !/^[a-f0-9]{40}$/.test(f.sha)) throw Error("Invalid file response");
        const dest=root+"/"+path;
        const hash=await run("mkdir -p "+quote(dest.slice(0,dest.lastIndexOf("/")))+
          " && printf '%s' "+quote(raw)+" | base64 -d > "+quote(dest)+
          " && git hash-object "+quote(dest));
        if (hash!==f.sha) throw Error("GitHub blob hash mismatch");
      } catch(e) {errors[path]=err(e);}
    }
    if (!errors["scripts/pqa_weekly.py"]&&!errors["scripts/pqa_sources.py"]&&!errors["scripts/pqa_validate.py"]) {
      try {
        sources=JSON.parse(await run("python3 "+quote(root+"/scripts/pqa_weekly.py")+
                            " --repo "+quote(root)+" --helpers "+quote(helpers)));
      } catch(e) {errors.local_audit=err(e);}
    }
    // A green badge is insufficient: require the actual run/job and browser log.
    try {
      const status=await read("get_commit_combined_status",{repo_full_name:repository,commit_sha:sha});
      const match=status.statuses.find(s=>s.context==="PALATE / offentlig app");
      const runId=match?.target_url?.match(/^https:\/\/github\.com\/enhatafskum\/project-palate\/actions\/runs\/(\d+)$/)?.[1];
      if (match?.state!=="success" || !runId) throw Error("No green public receipt on pinned commit");
      const runs=await read("fetch_commit_workflow_runs",{repo_full_name:repository,commit_sha:sha,event:"push"});
      const runInfo=runs.workflow_runs.find(r=>String(r.id)===runId && r.name==="PALATE PQA" &&
         r.conclusion==="success" && r.status==="completed" && (!r.head_sha||r.head_sha===sha));
      if (!runInfo) throw Error("Public receipt run is not verified for this commit");
      const jobs=await read("fetch_workflow_run_jobs",{repo_full_name:repository,run_id:Number(runId)});
      const matches=jobs.jobs.filter(x=>x.name==="validate"&&x.conclusion==="success"&&
          (!x.head_sha||x.head_sha===sha)&&String(x.run_id)===runId);
      if (matches.length!==1) throw Error("Expected one verified validate job");
      const job=matches[0];
      const step=job.steps.find(s=>s.name==="Verify published files and browser on GitHub Pages");
      if (step?.conclusion!=="success") throw Error("Public verification step missing");
      const log=await read("fetch_workflow_job_logs",{repo_full_name:repository,job_id:job.id});
      const lines=log.content.split("\n");
      const pubStart=lines.findIndex(l=>l.includes("##[group]Run python scripts/pqa_public.py"));
      const pass=pubStart<0?null:lines.slice(pubStart).find(l=>l.includes("PASS published files, browser data and KPIs:"));
      const sandbox=lines.filter(l=>/PASS (sandbox\/dashboard\.html|sandbox\/index\.html|index\.html).*UI, error and recovery/.test(l));
      if (!lines.some(l=>l.includes(sha))||!pass) throw Error("Concrete public browser proof missing");
      browser={status:"verificeret",sha,run:match.target_url,public_line:pass,sandbox_lines:sandbox,
               sandbox_verified:["sandbox/dashboard.html","sandbox/index.html","index.html"].every(p=>
                   sandbox.some(l=>l.includes("PASS "+p+" ")))};
    } catch(e) {browser={status:"ikke verificeret",evidence:err(e)};}
    // Latest data PR remains a separate historical check. Report concrete
    // metadata for the final review; do not assume an old green run covers main.
    try {
      const resp=await read("fetch",{url:"https://api.github.com/repos/"+repository+
        "/commits?sha="+sha+"&path=scripts%2Fpqa_snapshot.json&per_page=1"});
      const commits=JSON.parse(resp.content);
      const dataSha=commits[0].sha;
      if (!/^[a-f0-9]{40}$/.test(dataSha)) throw Error("Missing data commit");
      const prs=JSON.parse((await read("fetch",{url:"https://api.github.com/repos/"+repository+
           "/commits/"+dataSha+"/pulls"})).content);
      latestDataPR={data_sha:dataSha,prs:prs.map(p=>({number:p.number,merged_at:p.merged_at,
          base:p.base?.ref,head_sha:p.head?.sha,merge_commit_sha:p.merge_commit_sha,url:p.html_url}))};
    } catch(e) { latestDataPR={status:"ikke verificeret",evidence:err(e)}; }
    let finalSha, stableLibraryEnd=false;
    if (sources) {
      try {
        const all=[]; let cursor=null; const seen=new Set();
        do {
          const response=await tools.mcp__codex_apps__library_list({surface:"library",library_path:"/Project PALATE",limit:200,...(cursor?{cursor}:{})});
          const p=response.structuredContent;
          if (response.isError||!p||p.warnings?.length) throw Error("Incomplete final Library list");
          all.push(...p.items); cursor=p.next_cursor;
          if (cursor && seen.has(cursor)) throw Error("Repeated Library cursor");
          seen.add(cursor);
        } while (cursor);
        stableLibraryEnd=Object.keys(sources.sources).length===5 && Object.values(sources.sources).every(v=>{
          const matches=all.filter(x=>x.library_file_id===v.id);
          return matches.length===1 && String(matches[0].version_id)===v.version;
        });
      } catch(e) {errors.final_library=err(e);}
    }
    try {finalSha=await main();} catch(e) {errors.final_main=err(e);}
    const stableMain=sha===finalSha;
    if (sources) {
      sources.checks["PQA-11"]={status:browser?.sandbox_verified?"verificeret":"ikke verificeret",evidence:browser};
      sources.checks["PQA-12"]={status:browser?.status||"ikke verificeret",evidence:browser};
      if (!stableMain || !sources.stable_library || !stableLibraryEnd) {
        for (const item of Object.values(sources.checks)) {
          if (item.status==="verificeret") item.status="ikke verificeret";
        }
      }
    }
    return {code_ref:codeRef,start_sha:sha,final_sha:finalSha,stable_main:stableMain,stable_library_end:stableLibraryEnd,
      sources,browser,latest_data_pr:latestDataPR,errors,
      overall:"Kræver samlet vurdering af alle 14 PQA-punkter. Ingen automatisk godkendelse."};
  } finally {await run("rm -rf -- "+quote(root));}
}
