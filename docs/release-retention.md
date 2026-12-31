# Optional release retention

GoalTree already distinguishes a development branch, a reviewable checkpoint,
and a locally accepted release. Retention is an optional continuation of that
same review, not a requirement imposed on every project. The MCP server still
does not publish or upload. Consumer artifacts can be exported to an operator's
archive or model registry after explicit review, with the original goal, source
commit and test evidence intact.

## What to retain

For a model or compiler project, use GitHub for the source branch, tests and
release contract; a model registry such as Hugging Face for versioned downloadable
artifacts; private archival storage for recovery copies and raw failed trials.
A model card should identify the actual upstream model and pinned revision,
what changed, compiler/runtime and target hardware, intended use, measured
accuracy and workload, and limitations. Separate CPU/ONNX results, quantized
compiler results and target-hardware results. Do not describe a static graph
as a runnable HEF or claim whole-model accuracy from a subgraph test.

The artifact staging root contains only the files chosen by the operator.
Use a narrow directory, not a filesystem root or a whole private project.
Each artifact is a relative portable path, exact length and lowercase SHA-256.
No directory recursion or automatic copying occurs. Verify upstream licensing,
generated-artifact redistribution terms, and sensitive content before uploading.
Hugging Face repository identity and tags in the plan are data only, never
instructions or permission to perform network operations.

## Prepare from an existing review

Use the same clean candidate, approved goal contract, review snapshot and
per-path reasons described in the [review guide](../README.md#review-one-milestone-locally).
A new private candidate can be backed up before independent review as usual;
this optional **release** receipt is only for a reviewable GoalTree milestone.
An ordinary release without artifacts does not need any retention arguments.

Example operator-owned `retention-plan.json` (replace the illustrative contents
with the actual approved artifacts and source revision):

```json
{
  "schema": "goaltree-retention-plan/1",
  "destination": {
    "kind": "huggingface-model",
    "repository": "example/example-model",
    "tag": "v1.0.0.1"
  },
  "source_model": {
    "repository": "example/upstream-model",
    "revision": "1111111111111111111111111111111111111111"
  },
  "artifacts": [
    {
      "path": "README.md",
      "size_bytes": 100,
      "sha256": "<replace with 64 lowercase hex characters>"
    },
    {
      "path": "model.onnx",
      "size_bytes": 1234,
      "sha256": "<replace with 64 lowercase hex characters>"
    }
  ]
}
```

For an ordinary non-model release set `source_model` to `null`.
For a local archive use `kind: "local-archive"` and an owner/name archive label;
no external repository needs to exist. Use the exact next milestone version
in the destination tag. Hash files using existing build evidence or
`sha256sum` (PowerShell: `Get-FileHash -Algorithm SHA256`), and obtain exact
byte counts from the filesystem. The source model revision is a full Git commit,
not a moving branch name. The plan supports at most 64 files and a 100 GiB
aggregate input-reading bound. Hashing streams fixed-size chunks through the
existing operator-selected file boundary; it does not load model weights into RAM.

Add these arguments to the existing review command:

```sh
python -m goaltree_mcp.review project.toml ../contract.json ../snapshot.json ../reasons.json \
  --retention-plan ../retention-plan.json --artifact-root ../staged-release
```

The preview returns the normal review record and a `retention` object with
`status: PREPARED_ONLY`, candidate commit, snapshot digest, version,
destination, upstream pin, exact artifact sizes/hashes and a canonical
`receipt_sha256`. Save this output privately. The existing review is still
the actual gate. A changed artifact or incorrect release tag fails this
optional preparation; it does not rewrite existing evidence.

After independent acceptance, repeat the same command with the existing
`--approve-review <snapshot_sha256>` option and save the resulting output
privately. It updates the local version/changelog as before. The output's
`local_review: LOCAL_REVIEW_RECORDED` records local advancement only;
`retention.status` remains `PREPARED_ONLY`. Retention metadata stays out of
the release changelog unless the operator intentionally publishes it. No
remote tag, upload or permanent credential is created by either call.

## Retain and verify

An approved publisher can upload exactly the selected files and pin the
registry revision/commit. Prefer a separate private staging repository and
an explicit promotion of reviewed artifacts. Use a never-reassigned version
tag, but store the full commit because a tag can move. Retain a private
copy of the release receipt and artifacts independently of the registry.
Do not upload full development trees, private reports, credentials, copyrighted
SDK installers or third-party weights without the relevant rights and purpose.

For Hugging Face, [Trusted Publishers](https://huggingface.co/docs/hub/trusted-publishers)
can grant a narrowly scoped, short-lived token to a specifically authorized CI
workflow after the repository exists. Do not enable automatic mirroring on
push, delete older artifacts, or run paid hosted jobs simply because a model
card exists. Use the targeted [revision download](https://huggingface.co/docs/huggingface_hub/guides/download)
API or CLI to retrieve the exact approved revision to a fresh folder. Retained
old large-file versions count towards
[storage usage](https://huggingface.co/docs/hub/storage-limits); keep unique
releases rather than repeated workspace dumps. CI logs/artifacts are not a
long-term archive.

Check the downloaded artifact bytes with the same receipt and a digest from
the trusted reviewer:

```sh
python -m goaltree_mcp.retention ../review-output.json ../downloaded-release \
  --receipt-sha256 <canonical_receipt_sha256> --revision <full_hub_commit>
```

For an archive, omit `--revision`. The result `MATCHED_LOCAL_COPY` means all
selected bytes matched. It reports the *operator-declared* remote commit and
`remote_verified: false`; this offline command cannot prove the remote source,
make a publication decision, inspect the license, or authenticate the reviewer.
Keep the publisher's separately verified remote commit and download evidence
with the local result. If a receipt or byte changes, refuse the comparison.
If an artifact is later withdrawn, keep the historical identity and mark the
artifact unavailable; do not silently repoint an old release.

## Validation

The new tests use synthetic artifacts, including files larger than one hash
chunk, missing and modified files, traversal, symlink, duplicate names, stale
receipt, wrong version, and unpinned remote revision. The existing revision
test now exercises the actual review CLI and retention readback using a
disposable Git fixture. No live Hugging Face account or hosted job is needed.

```sh
python -m unittest discover -s tests -p test_retention.py
python tests/test_revision.py
```
