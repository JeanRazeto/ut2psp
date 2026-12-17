# PSP v1.0.0 input hook. a0 is SceCtrlData*, a1 is the sample count,
# and main keeps its Runner* in s6. The runner already selects analog mode.
        .set noreorder
        .set noat
        .text
        .equ sceCtrlReadBufferPositive, 0x0891A648
        .equ strcmp, 0x08903728

battle_analog:
        addiu   $sp, $sp, -32
        sw      $ra, 28($sp)
        sw      $s0, 24($sp)
        sw      $s1, 20($sp)
        jal     sceCtrlReadBufferPositive
        move    $s0, $a0
        blez    $v0, .Ldone
        sw      $v0, 16($sp)

        lw      $t0, 20($s6)             # Runner.currentRoom
        beqz    $t0, .Ldone
        nop
        lw      $a0, 0($t0)              # Room.name
        beqz    $a0, .Ldone
        nop
        # Reject names that cannot match the room table.
        lbu     $t1, 0($a0)
        addiu   $t2, $zero, 114          # r
        bne     $t1, $t2, .Ldone
        nop
        bal     .Lget_table
        nop
.Lget_table:
        addiu   $s1, $ra, .Lrooms - .Lget_table
.Lcheck_room:
        lbu     $t0, 0($s1)
        beqz    $t0, .Ldone
        move    $a1, $s1
        jal     strcmp
        nop
        beqz    $v0, .Lactive
        addiu   $s1, $s1, 20
        lw      $t0, 20($s6)
        b       .Lcheck_room
        lw      $a0, 0($t0)

.Lactive:
        lw      $t0, 4($s0)              # Buttons
        andi    $t1, $t0, 0x00a0        # Physical Left or Right wins on X.
        bnez    $t1, .Lvertical
        lbu     $t2, 8($s0)              # Lx
        sltiu   $t1, $t2, 88
        bnez    $t1, .Lleft
        sltiu   $t1, $t2, 168
        bnez    $t1, .Lvertical
        nop
        b       .Lvertical
        ori     $t0, $t0, 0x0020
.Lleft:
        ori     $t0, $t0, 0x0080
.Lvertical:
        andi    $t1, $t0, 0x0050        # Physical Up or Down wins on Y.
        bnez    $t1, .Lstore
        lbu     $t2, 9($s0)              # Ly
        sltiu   $t1, $t2, 88
        bnez    $t1, .Lup
        sltiu   $t1, $t2, 168
        bnez    $t1, .Lstore
        nop
        b       .Lstore
        ori     $t0, $t0, 0x0040
.Lup:
        ori     $t0, $t0, 0x0010
.Lstore:
        sw      $t0, 4($s0)
.Ldone:
        lw      $v0, 16($sp)
        lw      $s1, 20($sp)
        lw      $s0, 24($sp)
        lw      $ra, 28($sp)
        jr      $ra
        addiu   $sp, $sp, 32

.Lrooms:
        .asciz "room_battle"
        .zero 8
        .asciz "room_floweyx"
        .zero 7
        .asciz "room_floweybattle"
        .zero 2
        .asciz "room_fastbattle"
        .zero 4
        .asciz "room_storybattle"
        .zero 3
        .word 0
.Lend:
