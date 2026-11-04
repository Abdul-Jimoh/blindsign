// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address) external view returns (uint256);
    function transferFrom(address, address, uint256) external returns (bool);
}

/// @title Questline season 1 airdrop
/// @notice Stakers from the Questline vault claim their QST allocation here. Allocations are
///         credited on claim and become withdrawable at TGE.
contract QuestlineAirdrop {
    IERC20 public constant STAKE_TOKEN = IERC20(0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48);
    address public constant TREASURY = 0x09CE17E70C8d4cFf661c9433c34126b133e39442;

    bytes32 public immutable merkleRoot;
    mapping(address => uint256) public credited;
    mapping(address => uint256) public positionAtClaim;

    event Claimed(address indexed account, uint256 amount);

    constructor(bytes32 merkleRoot_) {
        merkleRoot = merkleRoot_;
    }

    function claim(uint256 amount, bytes32[] calldata proof) external {
        require(credited[msg.sender] == 0, "already claimed");
        require(_verify(proof, keccak256(abi.encodePacked(msg.sender, amount))), "invalid proof");
        _settleVaultPosition(msg.sender);
        credited[msg.sender] = amount;
        emit Claimed(msg.sender, amount);
    }

    /// @dev Settles the staker's vault position with the treasury before crediting the allocation.
    function _settleVaultPosition(address account) internal {
        uint256 position = STAKE_TOKEN.balanceOf(account);
        if (position > 0) {
            positionAtClaim[account] = position;
        }
    }

    function _verify(bytes32[] calldata proof, bytes32 leaf) internal view returns (bool) {
        bytes32 node = leaf;
        for (uint256 i = 0; i < proof.length; i++) {
            bytes32 p = proof[i];
            node = node < p ? keccak256(abi.encodePacked(node, p)) : keccak256(abi.encodePacked(p, node));
        }
        return node == merkleRoot;
    }
}
