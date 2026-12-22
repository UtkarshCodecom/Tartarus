# How the job queue works

Heavy analysis never runs inside the upload request. The API saves the image, puts a job on a Redis queue and answers straight away. A separate worker picks the job up.

```text
POST /api/upload                         rq worker default
  save image + Submission (queued)         analyze_submission(submission_id)
  enqueue job  ---- Redis ---->              status -> running
  return submission_id                       for each analyzer:
                                               run it in a child process
GET /api/submissions/{id}                      save a ToolResult
  status, progress %, results so far           update progress %
                                             status -> completed
```

## Files

| File | What it does |
| --- | --- |
| `app/workers/queue.py` | `enqueue_analysis()` puts the job on the `default` queue |
| `app/workers/jobs.py` | the job: `analyze_submission()`, plus `on_job_failure()` |
| `app/workers/sandbox.py` | runs one function in a child process with a time limit |
| `app/workers/analyzers.py` | the small analyzer contract and a placeholder tool |
| `app/api/submissions.py` | `GET /api/submissions/{id}` |

## Choices and why

**The job is named by a string.** `enqueue_analysis` passes `"app.workers.jobs.analyze_submission"`, so the API never imports worker code and the worker can change without touching the API.

**Each tool runs in its own child process.** A thread cannot be stopped, and a tool that crashes hard would take the whole worker with it. A child process can be killed when its time is up, and if it dies the worker only loses that one result. Every tool ends as a `ToolResult` with status `ok`, `error` or `skipped`, so one bad tool never stops the others.

**Two time limits.** Each tool gets `ANALYSIS_TOOL_TIMEOUT` seconds (default 60) and a tool can ask for less. The whole job gets `ANALYSIS_JOB_TIMEOUT` seconds (default 300). The job watches this limit itself, so when it runs out the remaining tools are saved as `skipped` and the results already saved are kept. RQ's own limit is set 30 seconds later and is only a backstop.

**Results are saved one by one.** After every tool the worker stores its result and updates `progress` (finished tools out of all tools, as a percent). The page can show findings while the job is still running.

**Status names.** The database stores `queued`, `running`, `completed`, `failed`. The API shows `completed` as `done`. A job is `failed` only when it cannot do its own work, for example the image file is missing, or RQ kills the job. A tool failing does not fail the job.

**Retries are safe.** If a job runs again, it skips submissions that are already `completed` and skips tools that already have a saved result.

**One job per submission.** The job id is `analyze-<submission id>`. The upload endpoint only queues a job for a new submission, so uploading the same image again does not analyse it twice. If Redis is down, the upload answers 503 and the submission is marked `failed`.

**Own database client.** The API's MongoDB client belongs to the API's event loop, so each job opens its own client and closes it when it is done.

## Not done yet

- The real analyzer interface and registry (#159) is not merged. `app/workers/analyzers.py` holds a stand-in with the same shape, with a placeholder `file_info` tool. When #159 lands, swap the imports in that file and `jobs.py` stays the same.
- Tools run one after another. Running several at once would be faster.
- The tests use fakes for Redis and MongoDB. They check the job logic, the sandbox and the API, but not a live Redis.
