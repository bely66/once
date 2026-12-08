# Secret scan fixes in the core

**Their words:**

> i wanna fix the core before we do anything else dont wait for the other tracks and only touch the core files that you own
> 1 secrets
> these 3 commands are currently storing the actual secret in both the entry text and the file name
>
> ```
> once add "The staging password is [removed], use it for the smoke test" --why x
> once add "curl -u admin:[removed] https://x.io works for staging" --why x
> once add "Use [removed] to log in to staging" --why x
> ```
>
> we need to scan and mask every field before writing anything and generate the id and file name from the masked text not the original text
> make sure we cover
>
> * password/token/key followed by is and a value of 6 or more characters
> * pw:
> * pass=
> * --password X
> * curl -u user:pass
> * Authorization Bearer or Basic regardless of the length
> * passwords inside urls
>
> the third example doesnt have a clear pattern that we can reliably detect so we need to explicitly tell the model in the protocol text to never store an actual value that can be used to log in and to reference the variable name instead
> 2 secret detection shouldnt destroy memories
> with a normal .env like this
>
> ```
> DATABASE_URL=[removed]
> REDIS_URL=[removed]
> ```
>
> the rule "Run the latest test suite before every commit" is being dropped because we think it contains a secret
> we should match .env values as whole words only and ignore common words or values shorter than 8 characters
> also we should never be deleting an entry when loading it just mask the secret and keep the rest of the entry
> 3 tests
> add a seperate unit test for every case mentioned above
> after every add operation in the tests search the entire .once folder including the file names and the temporary state folder and make sure the actual secret doesnt exist anywhere
> 4 commit
> once all of this is fixed and the tests are passing commit the changes and tell me how many tests we have now

**What I did:**

- I reproduced it in a throwaway project: the first two commands kept the value in the entry text and the file name, and the word "test" from the `.env` was being masked inside an ordinary rule.
- In `secretscan.py` I added patterns for: a cue word followed by is/was and a value of 6 or more characters; `pw:` and `pass=`; a `--password`-style flag with any value; `-u user:password`; `Authorization` with Bearer or Basic at any length. Passwords inside URLs were already covered.
- I changed the `.env` rule: a value under 8 characters is ignored, a plain lowercase word under 12 letters is ignored, and a longer one is ignored when the repo's tracked files use it. Matching stays whole-word.
- In `store.py`, loading no longer drops an entry that holds a secret: the value is masked in the entry and in its file, the rest is kept, and the person is told once to rotate the key.
- In `protocol.py` I told the model never to store a value that can be used to log in, even one that looks like an ordinary word, and to write the variable name.
- I wrote `tests/test_secret_cases.py`: 46 tests, one per case, and every add is followed by a search of `.once/` (file names included) and the state folder for the value.
- I changed two older tests whose expectation changed (a short plain word is no longer a secret; a file with a secret is masked and kept).
- The core has 113 unit tests now and they pass on both Python 3.9 builds here. I did not run the track tests.
- I committed the core files only.
- The third command still stores its value: no pattern catches it, as they said. Only the protocol text covers it.

**Files changed:**

- `solution/lib/secretscan.py`, `solution/lib/store.py`, `solution/lib/protocol.py`, `solution/lib/cli.py`
- `solution/tests/test_secret_cases.py` (new), `solution/tests/test_secretscan.py`, `solution/tests/test_store.py`

**Where it stands:**

Done and committed, not pushed. The helper agents for the three tracks are still running on their own files.
