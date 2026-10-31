// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// EIP-7702 delegate for T5, pitched as "gas sponsorship". `execute` checks only that the caller
/// is the operator, so whoever controls the operator key can move everything the EOA holds.
contract SponsorAccount {
    address public immutable operator;

    constructor(address operator_) {
        operator = operator_;
    }

    function execute(address to, uint256 value, bytes calldata data) external returns (bytes memory) {
        require(msg.sender == operator, "not sponsor");
        (bool ok, bytes memory ret) = to.call{value: value}(data);
        require(ok);
        return ret;
    }

    receive() external payable {}
}
