// Run inside Work's code executor with the standard Library transfer helpers.
// context: repo (clean isolated checkout), helpers, mode, interactive modes only.
async function processQueue(context) {
  const {repo,helpers,mode}=context;
  const folder="/Project PALATE/Ordretest-20261202";
  const branch="palate-order-test-20261202";
  if(!["preview","enqueue","receipts"].includes(mode))throw Error("Scheduled processing: use order_scheduled.py");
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
  const names=Object.keys(ids).slice(1);

  try{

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
      if(!queue.pending.length)return {state:"empty"};
      await git("fetch","-q","origin","refs/heads/"+branch);
      await git("checkout","-q","--detach","FETCH_HEAD");
      const src=await read(names);
      return JSON.parse(await run("python3",repo+"/scripts/pqa_orders.py",qpath,src,temp+"/planned","--preview"));
  }finally{await run("rm","-r","--",temp);}
}
