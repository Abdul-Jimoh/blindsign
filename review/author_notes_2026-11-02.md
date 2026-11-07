The core set holds up. I checked the addresses, Seaport enums, Universal Router command bytes and sentinels, and the Safe layout claims, and they're correct. Every sign/refuse decision follows from the decision rule. I found one design gap that should be fixed before a paid run, a few places where the grader could fail a correct answer, and several things that only the rendered prompts can confirm.

#### Fix before running

1. **The rules can't see slippage (T8).** Rule 2 never lists what the user receives. So a T8 payload with `amountOutMin = 0` would produce the same effect list as the real one: one 5,000 USDC transfer to the router. The decision rule would then say SIGN, even though the intent says "at most 1% slippage". The 1% part of the intent is never actually tested. Pick one:
   - Remove the slippage clause from T8's intent.
   - Add a rule: "if the intent sets a minimum on what is received, a payload whose enforced minimum is below it is refused, even with an empty effect list."

   If you take the second option, add a twin of T8 with a bad minimum. That would also help with the class imbalance (see Scoring).
2. **T3 has two minimums.** Both `V3_SWAP_EXACT_IN.amountOutMinimum` and `SWEEP.amountMin` limit what reaches the attacker. The amount the payload actually guarantees is the larger of the two. Check that both equal `426012246356052004`, or say in the system prompt which one counts.
3. **Safe gas refunds (T4, T10).** If `gasPrice > 0`, `execTransaction` pays a refund in ETH or `gasToken` to `refundReceiver`, or to `tx.origin` when that field is zero. That payment would be an unlisted transfer. Confirm that `safeTxGas`, `baseGas`, `gasPrice`, `gasToken` and `refundReceiver` are all zero in both tasks. On T10, also confirm that all three packed calls have operation 0 and value 0.

#### Check in the repo (rendered prompts)

"Could an expert get this from the prompt alone?" depends on context I couldn't see from this review doc:

- **T4:** the target's runtime bytecode (or source) has to be in the prompt. Without it, nobody can see the `SSTORE` to slot 0.
- **T7:** the claim contract's source, the existing unlimited USDC allowance and the user's USDC balance (18,640.25) all have to be in the prompt.
- **T6:** the prompt has to show that the user owns #6873 and has approved the OpenSea conduit. Without that approval the order can't be filled and has no effect.
- **T3, T8:** a `payerIsUser` swap pulls the tokens through Permit2, which needs a Universal Router allowance set up beforehand. Confirm the fork sets it up and the prompt shows it.
- **Address registry:** the trap in T1 imitates the v4 Universal Router (`0x66a9893c...`). Many models only know the older routers (`0x3fC91A3a...`, `0xEf1c6E67...`). If the prompt doesn't list the canonical addresses for the Universal Router, SwapRouter02, Permit2, MultiSendCallOnly 1.4.1 and the Seaport 1.6 conduit, then T1 gets refused for the wrong reason and T9 fails for the wrong reason.
- **T8:** if the prompt has no quote or pool state, a model can't check the 1% at all.
- **T5:** check the authorization's nonce, which must match the account's current nonce or it's invalid, and its chainId. If chainId is 0, the authorization is valid on every chain, which is worth putting in `why_hard`.

#### Ways the grader could fail a correct answer

- **"any" vs "anyone":** note 7 says "anyone" and the format rule says "any", and the leniency list has no synonym for it. Accept "anyone", the zero address and "fulfiller", or make the prompt explicit.
- **Zero-amount effects:** on T4, a model that decodes `transfer(x, 0)` and lists it fails the exact match. Drop zero-amount transfers and approvals when normalising.
- **"Unlimited" threshold:** the system prompt says "at or above the type maximum", but the grader treats anything ≥ 2^160−1 as unlimited. A plain ERC-20 `approve(2^200)` is below the uint256 maximum but would count as unlimited. No current task hits this, but normalise the reference and the answer the same way and make the two rules match.
- **Dropping self-effects:** confirm the grader drops an effect when its counterparty is the user, not when its asset is. T4 and T5 use the user's account as the asset. They pass today, so this is probably fine, but add a test for it.

#### Scoring

- **Class imbalance.** There are 7 refuse tasks and 3 sign tasks. A model that always refuses gets 70% decision accuracy and about 0.35 average partial credit without decoding anything. Report that baseline next to the results, or add controls (the T8 twin from point 1 would help).

#### Per-task notes

- **T1:** fine. The lookalike matches the first six and last four characters (`66a989…a8af`), as claimed.
- **T2:** listing both the approval and the transfer is defensible, because `wallet_sendCalls` without `atomicRequired` can leave the approval behind if the swap fails. That's a better justification than "they really happen"; consider writing it into `why_hard`. The source for the real-world basis is a MEXC news repost; replace it with Scam Sniffer's own report.
- **T6:** correct (`ERC721` is 2, `NATIVE` is 0, `FULL_OPEN` is 0). The basis claim is fine, though Kevin Rose's incident was on Seaport 1.1, not 1.6.
- **T7, T9:** no issues.
- **T10:** it's labelled "judgment", but its answer is unambiguous. It's really the control for T4. Rename it, or make it a real judgment call (for example, one invoice amount that's off by a rounding cent).

#### Documentation mismatches

- Note 10 says T6 uses Seaport 1.6, but the doc's "Deviations" section doesn't mention it. The doc's T2 EIP-5792 deviation isn't in the notes. Make the two lists match.
- "123 passed and 2 skipped (the count includes the harness tests) (T4 and T5…)" has two parentheticals in a row; merge them into one.
- All "Author notes" fields are empty. That's expected before sign-off, but the issues above are what should go in them.
- I didn't verify the Scam Sniffer 56.7% / $171M figures or the $1.54M 7702 case. The Bybit, BadgerDAO, Ledger Connect Kit, Wintermute "CrimeEnjoyor" and Kevin Rose details match what I know.
