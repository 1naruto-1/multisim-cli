# Third-Party Notices

## multisim-mcp (MIT)

Portions of this project are ported or adapted from [multisim-mcp](https://github.com/yxy050208/multisim-mcp):  
- Orthogonal wire routing and pin escape (`router.py`)
-  XML read/write preserving attribute newlines (`xmlio.py`)
-  Symbol pin placement, RefDes records and sheet sizing (`builder.py`)
-   Voltage probe insertion and time-weighted transient statistics (`sim.py`)
-   Inline model-card normalization (`parts.py`)
-   COM invocation and gen_py cache repair (`com.py`)
-   Structural template extraction (`structural.py`)

```
MIT License

Copyright (c) 2026 Multisim MCP contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## PKWare DCL tables

The Huffman tables in `codec.py` are fixed constants of the PKWare Data Compression Library (implode/explode) format, identical to those used by StormLib's pklib. The codec implementation itself is original.
