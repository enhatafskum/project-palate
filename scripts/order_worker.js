// Run inside Work's code executor with the standard Library transfer helpers.
// context: repo (clean isolated checkout), helpers, mode, optional stopAfter for tests.
async function processQueue(context) {
  const {repo,helpers,mode="process",stopAfter}=context;
  const folder="/Project PALATE/Ordretest-20261202";
  const branch="palate-order-test-20261202";
  const repository="enhatafskum/project-palate";
  const ids={"ordrer.json":"libfile_25134bc8454c8191a6dc33a95228acd1",
    "Project_PALATE_Lager.csv":"libfile_1a8bcc600bf8819196e55cf059e5c850",
    "Project_PALATE_Smagninger.csv":"libfile_7d40060633408191a19134e30a1eb226"};
  function quote(x){return "'"+String(x).replaceAll("'","'\\''")+"'";}
  async function shell(cmd){
    let r=await tools.exec_command({cmd,max_output_tokens:80000}), out=r.output;
    while(r.session_id && r.exit_code==null){
      r=await tools.write_stdin({session_id:r.session_id,chars:"",max_output_tokens:80000});out+=r.output;
    }
    if(r.exit_code!==0)throw Error(out.slice(-1200));
    return out.trim();
  }
  async function call(name,args){
    const r=await tools[name](args);
    const a=r.structuredContent?.structuredContent??r.structuredContent??r.content;
    if(r.isError || a.isError || a.status==="error" || a.results?.some(x=>x.status!=="succeeded"))throw Error(JSON.stringify(a).slice(0,500));
    return a;
  }
  const run=(...args)=>shell(args.map(quote).join(" "));
  const git=(...args)=>run("git","-C",repo,...args);
  const temp=await run("mktemp","-d");
  async function read(names){
    const list=await call("mcp__codex_apps__library_list",{library_path:folder+"/"});
    const indices=names.map(n=>{
      const i=list.items.findIndex(x=>x.library_file_id===ids[n] && x.name===n);
      if(i<0)throw Error("Missing pinned file: "+n);return String(i).padStart(3,"0");
    });
    const dest=await run("mktemp","-d",temp+"/read-XXXXXX");
    await shell("cd "+quote(dest)+" && printf %s "+quote(JSON.stringify({result:list,selection:indices.join(""),destination:"files"}))+
      " | python3 "+quote(helpers+"/library_download.py"));
    return dest+"/files"+folder;
  }
  async function replace(name,path,previous){
    const version=Number(await run("python3","-c","import os,sys;print(int(os.getxattr(sys.argv[1],'user.library-file-version')))",previous));
    await call("mcp__codex_apps__library_replace_library_file",{file:path,library_file_id:ids[name],expected_current_version:version,version_reason:"PALATE isolated order test"});
  }
  async function remote(name,args){return call("mcp__codex_apps__github_"+name,{repository_full_name:repository,...args});}
  async function publish(bundle,base,paths,message,verifySources){
    const entries=[];
    for(const path of paths){
      if(!["data/lager.csv","data/smagninger.csv","scripts/pqa_snapshot.json"].includes(path))throw Error("Unexpected export path");
      const blob=await remote("create_blob",{content:await run("base64","-w0",bundle+"/"+path),encoding:"base64"});
      entries.push({path,mode:"100644",type:"blob",sha:blob.sha});
    }
    const tree=await remote("create_tree",{base_tree_sha:await git("rev-parse",base+"^{tree}"),tree_elements:entries});
    const candidate="palate-record/test-"+base.slice(0,12)+"-"+message.split(" ").at(-1).slice(0,16);
    const checkedRef=await git("ls-remote","origin","refs/heads/"+candidate);
    let sha;
    if(checkedRef){
      sha=checkedRef.split(/\s+/)[0];
      await git("fetch","-q","origin","refs/heads/"+candidate);
      const actual=await git("show","-s","--format=%P %T %s",sha);
      if(actual!==base+" "+tree.sha+" "+message)throw Error("Conflicting candidate branch");
    }else{
      const commit=await remote("create_commit",{parent_sha:base,tree_sha:tree.sha,message});
      sha=commit.sha;
      await remote("create_branch",{branch_name:candidate,sha});
    }
    const checker=repo+"/scripts/order_check_pr.py";
    let number=Number(await run("python3",checker,"find",candidate));
    if(!number){
      const pr=await remote("create_pull_request",{head:candidate,base:branch,title:message,
        body:"Isoleret ordre med fuldt produktionsskema. PQA skal bestå før opdatering af testmålet."});
      number=pr.number;
    }
    let state;
    for(let attempt=0;attempt<20;attempt++){
      state=await run("python3",checker,"status",sha,base,String(number));
      if(state==="success")break;
      await new Promise(resolve=>setTimeout(resolve,10000));
    }
    if(state!=="success")throw Error("PQA pending for PR "+number);
    await verifySources();
    await remote("update_ref",{branch_name:branch,expected_sha:base,sha,force:false});
    return sha;
  }
  const names=Object.keys(ids).slice(1);
  const start=Date.now();
  let completed=0,active=null;
  try{
    while(true){
      const qdir=await read(["ordrer.json"]), qpath=qdir+"/ordrer.json";
      const queue=JSON.parse(await run("cat",qpath));
      if(mode==="receipts")return {recent:queue.recent,processed:queue.processed||0};
      if(mode==="enqueue"){
        const incoming=context.order;
        if(!incoming || !/^[A-Za-z0-9_-]{1,80}$/.test(incoming.id) ||
          !Number.isFinite(Date.parse(incoming.received)))throw Error("Invalid order ID or time");
        const prior=queue.pending.find(o=>o.id===incoming.id);
        if(prior){
          const canonical=value=>Array.isArray(value)?value.map(canonical):
            value && typeof value==="object"?Object.fromEntries(Object.keys(value).sort().map(k=>[k,canonical(value[k])])):value;
          if(JSON.stringify(canonical(incoming))!==JSON.stringify(canonical(prior)))throw Error("Order ID conflict");
          return {state:"received",id:incoming.id};
        }
        const saved=queue.recent.find(o=>o.id===incoming.id);
        if(saved){
          const input=temp+"/verify-order.json";
          await shell("printf %s "+quote(JSON.stringify(incoming))+" > "+quote(input));
          const digest=await run("python3","-c","import hashlib,json,sys;print(hashlib.sha256(json.dumps(json.load(open(sys.argv[1])),sort_keys=True,ensure_ascii=False).encode()).hexdigest())",input);
          if(digest!==saved.digest)throw Error("Previously completed order ID has different content");
          return {state:"verified",receipt:saved};
        }
        queue.pending.push(incoming);
        const file=temp+"/ordrer.json";
        await shell("printf %s "+quote(JSON.stringify(queue,null,2))+" > "+quote(file));
        await replace("ordrer.json",file,qpath);
        const readback=JSON.parse(await run("cat",(await read(["ordrer.json"]))+"/ordrer.json"));
        if(!readback.pending.some(o=>o.id===incoming.id) && !readback.recent.some(o=>o.id===incoming.id)){
          throw Error("Order readback missing");
        }
        return {state:"received",id:incoming.id};
      }
      if(!queue.pending.length)return {state:completed?"completed":"empty",completed};
      active={queue,qpath,id:queue.pending[0].id};
      await git("fetch","-q","origin","refs/heads/"+branch);
      await git("checkout","-q","--detach","FETCH_HEAD");
      const base=await git("rev-parse","HEAD");
      const src=await read(names), out=temp+"/planned";
      async function plan(source,preview=false){
        return JSON.parse(await run("python3",repo+"/scripts/pqa_orders.py",qpath,source,out,...(preview?["--preview"]:[])));
      }
      if(mode==="preview")return await plan(src,true);
      let result=await plan(src), sha=result.commit;
      if(result.state!=="published"){
        for(const n of result.writes){
          const file="Project_PALATE_"+n+".csv";
          await replace(file,out+"/"+file,src+"/"+file);
          if(stopAfter===n)return {state:"partial",order:result.id};
        }
        const fresh=await read(names);
        const checked=await plan(fresh);
        if(checked.writes.length)throw Error("Source readback mismatch");
        const bundle=temp+"/bundle-"+completed;
        const prep=JSON.parse(await run("python3",repo+"/scripts/pqa_registration.py","--library",fresh,"--output",bundle).then(s=>s.split("\n").at(-1)));
        if(prep.base!==base || !prep.files.length)throw Error("Empty or stale package");
        sha=await publish(bundle,base,prep.files,"PALATE order "+result.id+" "+result.digest,async()=>{
          const latest=await read(names);
          for(const file of names){
            await run("cmp","--",fresh+"/"+file,latest+"/"+file);
            const v="import os,sys;assert os.getxattr(sys.argv[1],'user.library-file-version')==os.getxattr(sys.argv[2],'user.library-file-version')";
            await run("python3","-c",v,fresh+"/"+file,latest+"/"+file);
          }
        });
        if(stopAfter==="commit")return {state:"awaiting receipt",sha};
      }
      await git("fetch","-q","origin","refs/heads/"+branch);
      await git("checkout","-q","--detach","FETCH_HEAD");
      const recovered=await plan(await read(names));
      if(recovered.state!=="published" || recovered.commit!==sha)throw Error("Published readback mismatch");
      const order=queue.pending.shift(),finished=new Date().toISOString();
      queue.recent=[...(queue.recent||[]),{id:order.id,digest:result.digest,commit:sha,
        received:order.received,finished,wait_seconds:Math.round((Date.parse(finished)-Date.parse(order.received))/1000)}].slice(-32);
      queue.processed=(queue.processed||0)+1;
      const day=new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Copenhagen"}).format(new Date());
      queue.days=queue.days||{};
      const stats=queue.days[day]||{orders:0,waitSeconds:0,longestWait:0};
      const delay=queue.recent.at(-1).wait_seconds;
      stats.orders++;stats.waitSeconds+=delay;stats.longestWait=Math.max(stats.longestWait,delay);
      queue.days[day]=stats;
      for(const old of Object.keys(queue.days).sort().slice(0,-35))delete queue.days[old];
      delete queue.lastFailure;
      const qout=temp+"/ordrer.json";
      await shell("printf %s "+quote(JSON.stringify(queue,null,2))+" > "+quote(qout));
      await replace("ordrer.json",qout,qpath);
      active=null;
      completed++;
      if(mode==="one")return {state:"verified",order:order.id,sha,completed,seconds:(Date.now()-start)/1000};
    }
  }catch(error){
    if(active && mode!=="preview"){
      const {queue,qpath,id}=active;
      queue.lastFailure={id,time:new Date().toISOString(),reason:String(error.message).slice(-500)};
      queue.failedAttempts=(queue.failedAttempts||0)+1;
      const failed=temp+"/ordrer.json";
      await shell("printf %s "+quote(JSON.stringify(queue,null,2))+" > "+quote(failed));
      try{await replace("ordrer.json",failed,qpath);}catch{/* Concurrent queue edits take precedence. */}
    }
    throw error;
  }finally{await run("rm","-r","--",temp);}
}
