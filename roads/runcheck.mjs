// Whether an Ingest run's files may be published (ingest.yml from_run): built from the commit being dispatched, finished with success,
// and holding an ingest-<ST> artifact for every state asked for.
//   node runcheck.mjs <run.json> <artifact names, one per line> <sha> <ST ...>   exits 1 with the reason
import fs from 'node:fs';

export function unpublishable(run, artifacts, sha, states) {
  if (run.head_sha !== sha) return `run ${run.id} was built from ${run.head_sha}, this is ${sha}: never publish output from other code`;
  if (run.status !== 'completed' || run.conclusion !== 'success') return `run ${run.id} is ${run.status}/${run.conclusion}, not completed/success`;
  const have = new Set(artifacts);
  const missing = states.filter((st) => !have.has(`ingest-${st}`));
  return missing.length ? `run ${run.id} has no ingest file for ${missing.join(' ')}` : '';
}

if (process.argv[1]?.endsWith('runcheck.mjs')) {
  const [runFile, artifactsFile, sha, ...states] = process.argv.slice(2);
  const why = unpublishable(JSON.parse(fs.readFileSync(runFile, 'utf8')), fs.readFileSync(artifactsFile, 'utf8').split('\n').filter(Boolean), sha, states);
  if (why) { console.error(`::error::${why}`); process.exit(1); }
  console.log(`run ${JSON.parse(fs.readFileSync(runFile, 'utf8')).id}: publishable`);
}
