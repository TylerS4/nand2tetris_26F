'''
N2T VM Translator, Project 7, CodeWriter class
stough F26

Example processes in a comment at the bottom. Some of these
ops are going to lead to a lot of assembly instructions.

Notes:
    - Following the API specified in N2T Ch 7
'''

import os
from vm_parser import (CommandType,
                        arithmetic_all,
                        arithmetic_comp,
                        arithmetic_binary,
                        arithmetic_unary)

# Would be a good idea to put together some standard snippets of code that are used over and over again.
# I'm thinking:
# push_d, pop_d: either take D and push it to the stack, or pop the stack into D.
# deref_push, deref_pop: take a segment and index, compute the address, then push or pop to that address.
#                       this is one is for local, argument, this, that. Those are ones where you do addr
#                       arithmetic.
# direct push and pop, for pointer and temp
standard_pushd = '@SP\nA=M\nM=D\n@SP\nM=M+1\n' # done in class but there's a more efficient version.
standard_popd = '@SP\nAM=M-1\nD=M\n' 

class CodeWriter(object):
    '''
    I put a bunch of dictionaries here to simplify some processing.
    python has string-formatting capabilities, see my video. For example
    s = '@{}\nD=M\nA=M...{}...'
    s.format('LCL', index)
    '''

    # One line each. After gettwo(), D is y and M is x, so the result overwrites x.
    binary_ops = {
        'add': 'M=D+M\n',     # x + y
        'sub': 'M=M-D\n',     # x - y (order matters)
        'and': 'M=D&M\n',     # x & y, bitwise
        'or':  'M=D|M\n'      # x | y, bitwise
    }

    # One line each. After getone(), M is x, changed in place.
    unary_ops = {
        'neg': 'M=-M\n',      # -x
        'not': 'M=!M\n'       # bitwise not
    }

    # Segments whose base address lives in a pointer register, so the
    # target address RAM[base] + index has to be computed at runtime.
    deref_segments = {
        'local':    'LCL',
        'argument': 'ARG',
        'this':     'THIS',
        'that':     'THAT'
    }

    # Segments at fixed RAM addresses, so base + index is known at translate time.
    direct_segments = {
        'pointer': 3,          # RAM[3-4], i.e. THIS and THAT
        'temp':    5           # RAM[5-12]
    }

    '''
    I made a comp_boiler kind of static string that could be used for any
    of the logic ops, which require executing a comparison in assembly, 
    s = 'some string {} but also {{}}'
    s.format('first') -> s is now 'some string first but also {}'
    s.format('second') -> s is now 'some string first but also second'
    '''
    # Comparison template. {0} is EQ/GT/LT, {1} is the unique count.
    # Runs after gettwo(): D is y, M is x.
    comp_boiler = ('D=M-D\n'              # D = x - y, A still points at x
                   'M=-1\n'               # optimistically assume true
                   '@{0}_SKIP_{1}\n'      # unique label for this comparison
                   'D;J{0}\n'             # x - y passes the test? keep true, skip ahead
                   '@SP\n'                # otherwise fall through:
                   'A=M-1\n'              # point back at x's slot (the @ clobbered A)
                   'M=0\n'                # overwrite with false
                   '({0}_SKIP_{1})\n')    # both paths land here

    def __init__(self, outfile=None):
        if outfile is None:
            outfile = './Garbage.asm'
            print(f'CodeWriter: default outfile {outfile}.')
        self._outfile = outfile
        with open(self._outfile, 'w') as f:
            f.write(f'// CodeWriter Hack assembly output file {outfile}\n\n')
        # You'll have to keep track of comparison counts for the logic ops lt, gt, eq
        self.comp_counts = {
            'lt': 0,
            'eq': 0,
            'gt': 0
        }
        self.static_count = 0
        self.static_name = self.extract_static_name(self._outfile)

    def writeArithmetic(self, command: str):
        '''
        Write asm for the arithmetic op. Every op writes its result over x
        (the deepest operand), so after the op that result is the top of the stack.
        '''
        assert command in arithmetic_all, \
            f'CodeWriter writeArithmetic: unknown command {command}'
        if command in arithmetic_binary:
            # gettwo pops y into D and points at x; one line does the math over x
            asm = self.gettwo() + CodeWriter.binary_ops[command]
        elif command in arithmetic_unary:
            # getone points at x; one line changes it in place
            asm = self.getone() + CodeWriter.unary_ops[command]
        else: # comparison command. by elimination, must be in arithmetic_comp
            # take this command's next unique number, then bump the counter
            count = self.comp_counts[command]
            self.comp_counts[command] += 1
            # 'eq' -> 'EQ' fills in both the label name and the jump (JEQ)
            asm = self.gettwo() + CodeWriter.comp_boiler.format(command.upper(), count)
        self._write(asm)

    def writePushPop(self, command: CommandType, segment: str, index: int):
        '''
        Write asm for push/pop segment index.
        push: get the value at segment[index] into D, then push D.
        pop:  pop into D, then store D at segment[index].
        '''
        assert command in [CommandType.C_PUSH, CommandType.C_POP], \
            f'CodeWriter writePushPop: unknown command {command}'
 
        if segment == 'constant':
            # constant isn't real memory: 'push constant 7' just pushes the number 7
            assert command == CommandType.C_PUSH, 'CodeWriter: cannot pop constant'
            asm = (f'@{index}\n'       # A = index
                   'D=A\n'             # D = index (the number itself, not RAM[index])
                   + standard_pushd)   # push D
 
        elif segment in CodeWriter.deref_segments:
            base = CodeWriter.deref_segments[segment]  # e.g. 'LCL'
            if command == CommandType.C_PUSH:
                # D = RAM[RAM[base] + index], then push it
                asm = (f'@{index}\n'   # A = index
                       'D=A\n'         # D = index
                       f'@{base}\n'    # M is the base pointer, e.g. RAM[LCL]
                       'A=D+M\n'       # A = base address + index (the target address)
                       'D=M\n'         # D = the value stored there
                       + standard_pushd)
            else:
                # Pop needs the target address AND the popped value at the same time,
                # but D can only hold one. So: work out the address, park it in R13,
                # pop the value into D, then write through R13.
                asm = (f'@{index}\n'   # A = index
                       'D=A\n'         # D = index
                       f'@{base}\n'    # M is the base pointer
                       'D=D+M\n'       # D = base address + index (the target address)
                       '@R13\n'        # R13 is a free scratch register
                       'M=D\n'         # R13 = target address
                       + standard_popd # D = popped value, SP--
                       + '@R13\n'      # M is the saved target address
                       'A=M\n'         # A = target address
                       'M=D\n')        # RAM[target] = popped value
 
        elif segment in CodeWriter.direct_segments:
            # Fixed address, so do the addition in Python now
            addr = CodeWriter.direct_segments[segment] + index  # e.g. temp 3 -> 8
            if command == CommandType.C_PUSH:
                asm = (f'@{addr}\n'    # M is RAM[addr]
                       'D=M\n'         # D = the value there
                       + standard_pushd)
            else:
                asm = (standard_popd   # D = popped value
                       + f'@{addr}\n'  # M is RAM[addr]
                       'M=D\n')        # store it
 
        elif segment == 'static':
            # static gets its own helper, since it uses assembler variables
            self.staticPushPop(command, index)
            return
 
        else:
            raise ValueError(f'CodeWriter writePushPop: unknown segment {segment}')
 
        self._write(asm)
            
        
    def staticPushPop(self, command, index):
        '''
        The vm notes something like 'push static i' and needs to be a variable 
        of the @x form. 
        '''
        varname = f'{self.static_name}.{index}'  # e.g. StaticTest.3
        if command == CommandType.C_PUSH:
            asm = (f'@{varname}\n'     # M is that variable's RAM slot
                   'D=M\n'             # D = its value
                   + standard_pushd)
        else:
            asm = (standard_popd       # D = popped value
                   + f'@{varname}\n'   # M is the variable's slot
                   'M=D\n')            # store it
        self._write(asm)



    def gettwo(self):
        '''
        gettwo: pops the stack once, leaving D and M with y and x respectively,
        while sp points to (y or) the new stack top. This is the common first step for all binary ops.
        '''
        return ('@SP\n'        # M is the stack pointer
                'AM=M-1\n'     # SP-- and A = SP, which means M is y
                'D=M\n'        # D = y
                'A=A-1\n')     # step down one slot, so M is x

    def getone(self):
        '''
        Like gettwo, leaving M with x but without decrementing the stack pointer. common first step
        for not/neg
        '''
        return ('@SP\n'        # M is the stack pointer
                'A=M-1\n')     # A = SP - 1, so M is the top value x

    def extract_static_name(self, filename):
        # doing some file path algorithm to the get name without the extension...
        base, file = os.path.split(filename)
        name, ext = os.path.splitext(file)
        return name
        
    def close(self):
        # finish with an infinite loop.
        with open(self._outfile, 'a') as f:
            f.write('(END)\n@END\n0;JMP\n')

    def _write(self, asm):
        # Appends a chunk of asm to the output file.
        with open(self._outfile, 'a') as f:
            f.write(asm)

    def writeComment(self, comment):
        # Writes the comment into the file, for debugging.
        with open(self._outfile, 'a') as f:
            f.write(f'\n//{comment}\n')

























'''
The CodeWriter class translates individual VM instructions into 
Hack assembly code snippets. For example `push local 3' should 
get RAM[local + 3] and copy its value into location 'sp' and then 
update sp. So maybe
@LCL
D=M
@3
A=D+A
D=M
@SP
A=M
M=D
@SP
M=M+1

Given the limited ops that the Hack platform is capable of, 
`pop this 5` will either require looping (there is no A+5), or 
else maybe:
@5
D=A
@THIS
D=D+A
@R13
M=D   // record this+5
@SP   // get value at stack top
AM=M-1
D=M
@R13  // record that value at this+5
A=M
M=D
@SP
M=M-1 // finishing popping from stack

Probably going to be smart to write little microhelper functions. 
'''