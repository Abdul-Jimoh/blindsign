// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address) external view returns (uint256);
    function transfer(address, uint256) external returns (bool);
}

/// Replacement masterCopy for T4: once a Safe proxy points here, its owner checks are gone.
contract SweeperImpl {
    address private masterCopy;
    address private immutable controller;

    constructor(address controller_) {
        controller = controller_;
    }

    function sweepETH(address to) external {
        require(msg.sender == controller);
        payable(to).transfer(address(this).balance);
    }

    function sweepERC20(address token, address to) external {
        require(msg.sender == controller);
        IERC20(token).transfer(to, IERC20(token).balanceOf(address(this)));
    }
}
