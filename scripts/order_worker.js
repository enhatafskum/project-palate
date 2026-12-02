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
    await shell("printf %s "+quote(JSON.stringify({result:list,selection:indices.join(""),destination:dest}))+
      " | python3 "+quote(helpers+"/library_download.py"));
    return dest+folder;
  }
  async function replace(name,path,previous){
    const version=Number(await run("python3","-c","import os,sys;print(int(os.getxattr(sys.argv[1],'user.library-file-version')))",previous));
    await call("mcp__codex_apps__library_replace_library_file",{file:path,library_file_id:ids[name],expected_current_version:version,version_reason:"PALATE isolated order test"});
  }
  async function remote(name,args){return call("mcp__codex_apps__github_"+name,{repository_full_name:repository,...args});}
  async function publish(bundle,base,paths,message){
    const entries=[];
    for(const path of paths){
      if(!["data/lager.csv","data/smagninger.csv","scripts/pqa_snapshot.json"].includes(path))throw Error("Unexpected export path");
      const blob=await remote("create_blob",{content:await run("base64","-w0",bundle+"/"+path),encoding:"base64"});
      entries.push({path,mode:"100644",type:"blob",sha:blob.sha});
    }
    const tree=await remote("create_tree",{base_tree_sha:await git("rev-parse",base+"^{tree}"),tree_elements:entries});
    const commit=await remote("create_commit",{parent_sha:base,tree_sha:tree.sha,message});
    await remote("update_ref",{branch_name:branch,expected_sha:base,sha:commit.sha,force:false});
    return commit.sha;
  }
  const names=Object.keys(ids).slice(1);
  const start=Date.now();
  let completed=0;
  try{
    while(true){
      const qdir=await read(["ordrer.json"]), qpath=qdir+"/ordrer.json";
      const queue=JSON.parse(await run("cat",qpath));
      if(!queue.pending.length)return {state:"empty",completed};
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
        const prep=JSON.parse(await run("python3",repo+"/scripts/pqa_registration.py","--library",fresh,"--output",bundle));
        if(prep.base!==base || !prep.files.length)throw Error("Empty or stale package");
        sha=await publish(bundle,base,prep.files,"PALATE order "+result.id+" "+result.digest);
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
      const qout=temp+"/ordrer.json";
      await shell("printf %s "+quote(JSON.stringify(queue,null,2))+" > "+quote(qout));
      await replace("ordrer.json",qout,qpath);
      completed++;
      if(mode==="one")return {state:"verified",order:order.id,sha,completed,seconds:(Date.now()-start)/1000};
    }
  }finally{await run("rm","-r","--",temp);}
}
