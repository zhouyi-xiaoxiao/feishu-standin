# 「没有依据的话」的例句 / Cases for the unfounded-claim checks

All sentences are invented; none comes from a real chat. 例句全部自己编的，没有一句来自真实聊天。

- `written_for.jsonl`: written before the rules, and the rules in `src/standin/facts.py` were written against it. 先于规则写好，规则对着它写。
- `held_out.jsonl`: written by someone who had not seen the rules, and not opened until they were finished. SHA-256 of the file, fixed before the rules existed: `5fd22bc14edc5fba9eef25cf283df93625bae5ec2c6b2da7d068f9763f0a614a`. 由没看过规则的一方写，规则定稿前没有打开过；哈希在写规则之前就记在这里。

One case per line: `rule` (`done`: says something has been finished; `status`: says what the owner is doing or where), `block` (should it be held back), `lang`, `kind`, `text` (the reply), `context` (what was said before, `peer` or `owner`).
