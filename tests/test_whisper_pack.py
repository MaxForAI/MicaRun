import struct
import tempfile
from unittest import TestCase
from unittest.mock import patch

import test_core  # Add runtime to the import path.
from micarun.engines import RunError
from micarun.whisper_pack import batches, preamble


def tensor(name,shape,dtype=1):
    import math
    return (struct.pack(f"<{3+len(shape)}i",len(shape),len(name),dtype,*shape)+name
            +bytes(math.prod(shape)*(4 if not dtype else 2)))


class WhisperBlocks(TestCase):
    def parse(self,blob,bits=8):
        with tempfile.TemporaryFile() as file:
            file.write(blob)
            file.seek(0)
            return list(batches(file,bits))

    def test_prefix_and_reject_invalid_vocabulary(self):
        prefix=struct.pack("<12i",0x67676d6c,*range(1,11),1)+struct.pack("<2i",2,3)+bytes(24)
        with tempfile.TemporaryFile() as file:
            head=prefix+struct.pack("<2i",1,1)+b"x"
            file.write(head+b"body")
            self.assertEqual(preamble(file),head)
            self.assertEqual(file.read(),b"body")
            file.seek(0)
            file.write(prefix+struct.pack("<2i",1,129)+bytes(129))
            with self.assertRaises(RunError):
                preamble(file)

    def test_preserve_unquantized_arrays(self):
        for shape,name in [((2,3,4),b"audio.conv.weight"),((4,2),b"encoder.positional_embedding"),
                           ((32,),b"decoder.bias")]:
            blob=tensor(name,shape)
            item=self.parse(blob)[0][0]
            self.assertEqual(item.source,item.expected)
            self.assertEqual(len(item.final)+item.output,len(blob))

    @patch("micarun.whisper_pack.CHUNK",128)
    def test_slice_large_matrices_without_duplicating_headers(self):
        for bits,code,size in ((8,8,34),(5,6,22)):
            rows=self.parse(tensor(b"matrix",(32,5)),bits)
            self.assertEqual([len(g) for g in rows],[1,1,1])
            parts=[g[0] for g in rows]
            self.assertEqual([p.output for p in parts],[2*size,2*size,size])
            self.assertEqual(b"".join(p.final for p in parts),
                             struct.pack("<5i",2,6,code,32,5)+b"matrix")
            self.assertEqual([p.length for p in parts],[128,128,64])

    def test_reject_truncated_duplicate_and_unknown_tensors(self):
        original=tensor(b"weight",(32,8))
        for blob in (original[:-2],original+original,tensor(b"weight",(31,8)),
                     tensor(b"weight",(32,8),dtype=2),tensor(b"x\0y",(32,4)),b""):
            with self.assertRaises(RunError):
                self.parse(blob)
